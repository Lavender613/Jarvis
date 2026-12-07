import asyncio
import contextlib
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import jarvis.tools.server as server_module
from jarvis.__main__ import notify_watch
from jarvis.scheduler.watches import (
    FAIL_NOTIFY_AFTER,
    Watch,
    WatchStore,
    describe_change,
    fetch_text,
    visible_text,
    watch_pages,
)
from jarvis.tools.server import cancel_watch, list_watches, server, watch_page


@pytest.fixture
def store(tmp_path: Path) -> WatchStore:
    return WatchStore(tmp_path / "data" / "jarvis.db")


class _Page:
    """本機假網頁：測試中可以隨時改內容或狀態碼。"""

    def __init__(self) -> None:
        self.body = "<html><body><p>第一版</p></body></html>"
        self.status = 200
        self.content_type = "text/html; charset=utf-8"


@pytest.fixture
def page() -> Iterator[tuple[_Page, str]]:
    state = _Page()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            data = state.body.encode(state.content_type.split("charset=")[-1])
            self.send_response(state.status)
            self.send_header("Content-Type", state.content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: object) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield state, f"http://127.0.0.1:{httpd.server_address[1]}/"
    finally:
        httpd.shutdown()
        httpd.server_close()


def _watch(last_text: str, keyword: str | None = None) -> Watch:
    return Watch(1, "https://example.com", "測試頁", keyword, 60, last_text)


def test_visible_text_skips_scripts_and_normalizes_space() -> None:
    html = """<html><head><title>標題</title><style>p{}</style></head>
    <body><script>var x = 1;</script><p>  第一段\t文字 </p><div>第&amp;二段</div></body></html>"""
    assert visible_text(html) == "標題\n第一段 文字\n第&二段"


def test_fetch_text_reads_local_page(page: tuple[_Page, str]) -> None:
    state, url = page
    assert fetch_text(url) == "第一版"
    state.body = "<p>Big5 頁面</p>"
    state.content_type = "text/html; charset=big5"
    assert fetch_text(url) == "Big5 頁面"


def test_fetch_text_http_error_is_oserror(page: tuple[_Page, str]) -> None:
    state, url = page
    state.status = 500
    with pytest.raises(OSError):
        fetch_text(url)


@pytest.mark.parametrize("url", ["file:///C:/Windows/win.ini", "ftp://x.com/a", "example.com"])
def test_fetch_text_rejects_non_http(url: str) -> None:
    with pytest.raises(ValueError):
        fetch_text(url)


def test_describe_change_whole_page() -> None:
    assert describe_change(_watch("a\nb"), "a\nb") is None
    assert describe_change(_watch("a\nb"), "a\nb\n新的一行") == "新增：新的一行"
    assert describe_change(_watch("a\nb"), "a") == "刪除：b"


def test_describe_change_keyword_only_on_appear_or_disappear() -> None:
    assert describe_change(_watch("缺貨中", "有貨"), "缺貨 價格變了") is None
    assert describe_change(_watch("缺貨中", "有貨"), "現在有貨") == "「有貨」出現了"
    assert describe_change(_watch("現在有貨", "有貨"), "缺貨中") == "「有貨」不見了"
    assert describe_change(_watch("有貨 100 元", "有貨"), "有貨 90 元") is None


def test_store_take_due_once_per_interval(store: WatchStore) -> None:
    watch = store.add("https://example.com", "x", None, 60, "內容")
    now = time.time()
    assert store.take_due(now) == []
    assert [w.id for w in store.take_due(now + 3600)] == [watch.id]
    # 取出後下次檢查往後排一個間隔
    assert store.take_due(now + 3600) == []
    assert len(store.take_due(now + 7200)) == 1


def test_store_cancel(store: WatchStore) -> None:
    watch = store.add("https://example.com", "x", None, 60, "內容")
    assert store.cancel(watch.id) == watch
    assert store.active() == []
    assert store.cancel(watch.id) is None
    assert store.take_due(time.time() + 3600) == []


def _run_pages(
    store: WatchStore, fetch: Callable[[str], str], rounds: int
) -> list[tuple[int, str]]:
    """讓 watch_pages 跑 rounds 輪，每輪前把所有網頁設成該檢查了。"""
    calls: list[tuple[int, str]] = []

    async def main() -> None:
        for _ in range(rounds):
            with contextlib.closing(store._connect()) as conn:  # pyright: ignore[reportPrivateUsage]
                conn.execute("UPDATE watches SET next_check = 0")
            task = asyncio.create_task(
                watch_pages(store, lambda w, change: calls.append((w.id, change)), fetch, 10)
            )
            await asyncio.sleep(0.1)
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    asyncio.run(main())
    return calls


def test_watch_pages_notifies_only_on_change(store: WatchStore) -> None:
    watch = store.add("https://example.com", "x", None, 60, "第一版")
    texts = iter(["第一版", "第二版", "第二版"])
    calls = _run_pages(store, lambda _url: next(texts), 3)
    assert calls == [(watch.id, "新增：第二版")]


def test_watch_pages_notifies_once_after_repeated_failures(store: WatchStore) -> None:
    watch = store.add("https://example.com", "x", None, 60, "第一版")

    def broken(_url: str) -> str:
        raise OSError("連不上")

    calls = _run_pages(store, broken, FAIL_NOTIFY_AFTER + 2)
    assert calls == [(watch.id, f"連續 {FAIL_NOTIFY_AFTER} 次抓不到網頁：連不上")]
    # 恢復後失敗次數歸零，內容沒變也不通知
    assert _run_pages(store, lambda _url: "第一版", 1) == []


@pytest.fixture
def tool_store(monkeypatch: pytest.MonkeyPatch, store: WatchStore) -> WatchStore:
    """讓 MCP 工具寫到暫存資料庫。"""
    monkeypatch.setattr(server_module, "_watch_store", lambda: store)
    return store


def test_watch_page_tool_with_local_page(tool_store: WatchStore, page: tuple[_Page, str]) -> None:
    _state, url = page
    result = watch_page(url, label="測試頁", keyword="第一版")
    assert result["status"] == "watching"
    assert result["keyword_present_now"] is True
    # 只抓到「第一版」三個字，提醒可能要 JavaScript
    assert "warning" in result
    # 不把網頁內容回給模型
    assert "第一版" not in str({k: v for k, v in result.items() if k != "keyword"})
    [stored] = tool_store.active()
    assert (stored.label, stored.last_text) == ("測試頁", "第一版")


def test_watch_page_tool_rejects_bad_input(tool_store: WatchStore, page: tuple[_Page, str]) -> None:
    _state, url = page
    with pytest.raises(ValueError):
        watch_page(url, interval_minutes=5)
    with pytest.raises(ValueError):
        watch_page("file:///C:/Windows/win.ini")
    assert tool_store.active() == []


def test_watch_page_tool_unreachable_is_not_saved(
    tool_store: WatchStore, page: tuple[_Page, str]
) -> None:
    state, url = page
    state.status = 404
    with pytest.raises(OSError):
        watch_page(url)
    assert tool_store.active() == []


def test_list_and_cancel_watch_tools(tool_store: WatchStore) -> None:
    first = tool_store.add("https://a.example", "A", None, 60, "")
    tool_store.add("https://b.example", "B", "有貨", 30, "缺貨")
    listed = list_watches()["watches"]
    assert [w["label"] for w in listed] == ["A", "B"]
    assert listed[1]["keyword_present_now"] is False
    assert cancel_watch(first.id)["status"] == "cancelled"
    assert cancel_watch(first.id)["status"] == "not_found"
    assert [w["label"] for w in list_watches()["watches"]] == ["B"]


@pytest.mark.parametrize(
    ("name", "permission"),
    [("watch_page", "reversible"), ("list_watches", "read"), ("cancel_watch", "reversible")],
)
def test_watch_tools_permission(name: str, permission: str) -> None:
    [tool] = [t for t in asyncio.run(server.list_tools()) if t.name == name]
    assert tool.meta == {"jarvis/permission": permission}


def test_notify_watch_prints_and_reports_toast_failure(
    capsys: pytest.CaptureFixture[str],
) -> None:
    def broken(_title: str, _body: str) -> None:
        raise RuntimeError("壞掉")

    notify_watch(_watch("a"), "新增：b", broken)
    out = capsys.readouterr().out
    assert "網頁變化：測試頁" in out and "新增：b" in out
    assert "Windows 通知失敗：壞掉" in out
