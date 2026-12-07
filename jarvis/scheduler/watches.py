"""盯網頁變化（決定紀錄 013）：定時抓網頁的可見文字，有變化才通知。

MCP server 負責新增、列出、取消；JARVIS 主程式定時檢查並通知，兩邊共用 jarvis.db。
抓到的網頁內容只拿來比對，不送給 Claude。
"""

import asyncio
import difflib
import http.client
import re
import sqlite3
import time
import urllib.request
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

from jarvis.log import log_event

DEFAULT_INTERVAL_MIN = 60
MIN_INTERVAL_MIN = 15
# 連續失敗這麼多次才通知一次，避免網站暫時連不上就一直跳通知
FAIL_NOTIFY_AFTER = 3
# 可見文字少於這麼多字，多半是要 JavaScript 才會顯示內容的網頁
THIN_TEXT_CHARS = 50
# 通知裡變動片段的長度上限
SNIPPET_CHARS = 150

_BUSY_TIMEOUT = 5
_FETCH_TIMEOUT = 20
_MAX_BYTES = 2 * 1024 * 1024
_USER_AGENT = "Mozilla/5.0 (compatible; personal-page-watcher)"
# 這些標籤裡的文字不是使用者看得到的內容
_SKIP_TAGS = {"script", "style", "noscript", "template", "svg"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS watches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL,
    label TEXT NOT NULL,
    keyword TEXT,
    interval_min REAL NOT NULL,
    next_check REAL NOT NULL,
    last_text TEXT NOT NULL,
    fail_count INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
)
"""


@dataclass(frozen=True)
class Watch:
    id: int
    url: str
    label: str
    keyword: str | None
    interval_min: float
    # 上次成功抓到的可見文字，用來比對
    last_text: str

    @property
    def keyword_present(self) -> bool | None:
        return None if self.keyword is None else contains(self.last_text, self.keyword)


_COLUMNS = "id, url, label, keyword, interval_min, last_text"


class WatchStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=_BUSY_TIMEOUT, isolation_level=None)
        conn.execute(_SCHEMA)
        return conn

    def add(
        self, url: str, label: str, keyword: str | None, interval_min: float, text: str
    ) -> Watch:
        """新增要盯的網頁；text 是新增時抓到的內容，當作第一次比對的基準。"""
        now = time.time()
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT INTO watches (url, label, keyword, interval_min, next_check, last_text, "
                "created) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (url, label, keyword, interval_min, now + interval_min * 60, text, now),
            )
            assert cur.lastrowid is not None
            return Watch(cur.lastrowid, url, label, keyword, interval_min, text)

    def active(self) -> list[Watch]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM watches WHERE status = 'active' ORDER BY id"
            ).fetchall()
        return [Watch(*row) for row in rows]

    def cancel(self, watch_id: int) -> Watch | None:
        """停止盯某個網頁；找不到或已取消時回傳 None。"""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM watches WHERE id = ? AND status = 'active'",
                (watch_id,),
            ).fetchone()
            if row is not None:
                conn.execute("UPDATE watches SET status = 'cancelled' WHERE id = ?", (row[0],))
            conn.execute("COMMIT")
        return Watch(*row) if row is not None else None

    def take_due(self, now: float) -> list[Watch]:
        """取出該檢查的網頁，並把下次檢查時間往後排，同一輪只會被取出一次。"""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM watches "
                "WHERE status = 'active' AND next_check <= ? ORDER BY id",
                (now,),
            ).fetchall()
            conn.executemany(
                "UPDATE watches SET next_check = ? + interval_min * 60 WHERE id = ?",
                [(now, row[0]) for row in rows],
            )
            conn.execute("COMMIT")
        return [Watch(*row) for row in rows]

    def record_success(self, watch_id: int, text: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE watches SET last_text = ?, fail_count = 0 WHERE id = ?", (text, watch_id)
            )

    def record_failure(self, watch_id: int) -> int:
        """記一次抓取失敗，回傳目前連續失敗的次數。"""
        with closing(self._connect()) as conn:
            conn.execute("UPDATE watches SET fail_count = fail_count + 1 WHERE id = ?", (watch_id,))
            row = conn.execute(
                "SELECT fail_count FROM watches WHERE id = ?", (watch_id,)
            ).fetchone()
        return row[0]


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self.parts.append(data)


def visible_text(html: str) -> str:
    """取出網頁上看得到的文字，一行一段，空白整理過，方便比對。"""
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    lines = (re.sub(r"\s+", " ", line).strip() for line in "\n".join(parser.parts).splitlines())
    return "\n".join(line for line in lines if line)


def check_url(url: str) -> str:
    """只接受 http／https 網址；不合格時丟出 ValueError。"""
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"只能盯 http 或 https 網址：{url}")
    return url.strip()


def fetch_text(url: str) -> str:
    """抓網頁並回傳可見文字；連不上、HTTP 錯誤時丟出 OSError（含 urllib 的 URLError）。"""
    request = urllib.request.Request(check_url(url), headers={"User-Agent": _USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=_FETCH_TIMEOUT) as response:
            body: bytes = response.read(_MAX_BYTES)
            charset = response.headers.get_content_charset() or "utf-8"
    except http.client.HTTPException as err:
        # 例如傳到一半斷線（IncompleteRead），統一當成連線失敗
        raise OSError(f"讀取網頁失敗：{err!r}") from err
    try:
        html = body.decode(charset, errors="replace")
    except LookupError:
        # 網站宣告了 Python 不認得的編碼
        html = body.decode("utf-8", errors="replace")
    return visible_text(html)


def contains(text: str, keyword: str) -> bool:
    return keyword.casefold() in text.casefold()


def _clip(text: str) -> str:
    return text if len(text) <= SNIPPET_CHARS else text[: SNIPPET_CHARS - 1] + "…"


def describe_change(watch: Watch, new_text: str) -> str | None:
    """比對上次與這次的內容，有需要通知的變化就回傳說明，沒有回傳 None。"""
    if watch.keyword is not None:
        before, after = watch.keyword_present, contains(new_text, watch.keyword)
        if before == after:
            return None
        return f"「{watch.keyword}」{'出現了' if after else '不見了'}"
    if new_text == watch.last_text:
        return None
    old_lines, new_lines = watch.last_text.splitlines(), new_text.splitlines()
    diff = list(difflib.unified_diff(old_lines, new_lines, lineterm="", n=0))
    added = [line[1:] for line in diff if line.startswith("+") and not line.startswith("+++")]
    removed = [line[1:] for line in diff if line.startswith("-") and not line.startswith("---")]
    if added:
        return "新增：" + _clip(" / ".join(added))
    return "刪除：" + _clip(" / ".join(removed))


async def watch_pages(
    store: WatchStore,
    notify: Callable[[Watch, str], None],
    fetch: Callable[[str], str] = fetch_text,
    interval_s: float = 30,
) -> None:
    """每隔 interval_s 秒檢查到期的網頁；有變化或連續失敗時呼叫 notify(網頁, 說明)。"""
    while True:
        for watch in await asyncio.to_thread(store.take_due, time.time()):
            start = time.perf_counter()
            try:
                text = await asyncio.to_thread(fetch, watch.url)
            except (OSError, ValueError) as err:
                fails = await asyncio.to_thread(store.record_failure, watch.id)
                log_event("watch_failed", id=watch.id, error=str(err), fail_count=fails)
                if fails == FAIL_NOTIFY_AFTER:
                    message = f"連續 {fails} 次抓不到網頁：{err}"
                    await asyncio.to_thread(notify, watch, message)
                continue
            change = describe_change(watch, text)
            await asyncio.to_thread(store.record_success, watch.id, text)
            log_event(
                "watch_checked",
                id=watch.id,
                changed=change is not None,
                duration_s=round(time.perf_counter() - start, 3),
            )
            if change is not None:
                # 通知可能要跑外部程式（Windows 通知約 1 秒），放到執行緒避免卡住對話
                await asyncio.to_thread(notify, watch, change)
        await asyncio.sleep(interval_s)
