import asyncio
from datetime import datetime
from pathlib import Path

import pytest

import jarvis.tools.server as server_module
from jarvis.memory.conversations import ConversationStore, snippet
from jarvis.tools.server import delete_conversations, search_conversations, server

DAY = 86400


@pytest.fixture
def store(tmp_path: Path) -> ConversationStore:
    return ConversationStore(tmp_path / "jarvis.db")


def _at(day: str, hour: int = 12) -> float:
    return datetime.fromisoformat(f"{day}T{hour:02d}:00").astimezone().timestamp()


def test_add_and_search_requires_every_word(store: ConversationStore) -> None:
    store.add("推薦一家拉麵店", "可以試試信義區的一蘭", ["WebSearch"], "desktop", 365)
    store.add("明天天氣如何", "臺北晴天", ["mcp__jarvis__get_weather"], "terminal", 365)
    [turn] = store.search("拉麵 信義")
    assert turn.user_text == "推薦一家拉麵店"
    assert turn.tools == ("WebSearch",)
    assert turn.source == "desktop"
    assert store.search("拉麵 晴天") == []
    # 關鍵字出現在回答也算
    assert [t.user_text for t in store.search("晴天")] == ["明天天氣如何"]


def test_search_newest_first_and_like_wildcards_are_literal(store: ConversationStore) -> None:
    store.add("折扣 50% 的店", "甲", [], "desktop", 365)
    store.add("折扣 500 元", "乙", [], "desktop", 365)
    assert [t.answer for t in store.search("折扣")] == ["乙", "甲"]
    assert [t.answer for t in store.search("50%")] == ["甲"]
    assert store.search("_") == []


def test_search_by_days_and_date(store: ConversationStore) -> None:
    now = _at("2026-12-09")
    store.add("舊的", "a", [], "desktop", 365, now=now - 10 * DAY)
    store.add("昨天的", "b", [], "desktop", 365, now=_at("2026-12-08", 23))
    store.add("今天的", "c", [], "desktop", 365, now=now)
    assert [t.user_text for t in store.search(days=3, now=now)] == ["今天的", "昨天的"]
    assert [t.user_text for t in store.search(on_date="2026-12-08")] == ["昨天的"]


def test_search_needs_some_condition(store: ConversationStore) -> None:
    with pytest.raises(ValueError):
        store.search("  ")
    with pytest.raises(ValueError):
        store.search(on_date="12/08")


def test_add_prunes_turns_older_than_keep_days(store: ConversationStore) -> None:
    now = _at("2026-12-09")
    store.add("很久以前", "a", [], "desktop", 365, now=now - 400 * DAY)
    store.add("上個月", "b", [], "desktop", 365, now=now - 30 * DAY)
    store.add("現在", "c", [], "desktop", 365, now=now)
    assert [t.user_text for t in store.search(days=1000, now=now)] == ["現在", "上個月"]


def test_delete_by_ids_or_date_leaves_no_text(store: ConversationStore) -> None:
    secret = "我的暗號是藍色鸚鵡一二三"
    a = store.add(secret, "好", [], "desktop", 365, now=_at("2026-12-07"))
    store.add("昨天一", "x", [], "desktop", 365, now=_at("2026-12-08", 9))
    store.add("昨天二", "y", [], "desktop", 365, now=_at("2026-12-08", 20))
    keep = store.add("今天", "z", [], "desktop", 365, now=_at("2026-12-09"))
    assert [t.id for t in store.delete([a.id, 999])] == [a.id]
    assert [t.user_text for t in store.delete(on_date="2026-12-08")] == ["昨天一", "昨天二"]
    assert store.delete() == []
    assert [t.id for t in store.search(days=1000, now=_at("2026-12-09"))] == [keep.id]
    assert secret.encode("utf-8") not in store.path.read_bytes()


def test_snippet_keeps_text_around_first_hit() -> None:
    assert snippet("短句", ["短"]) == "短句"
    text = "前" * 500 + "關鍵字" + "後" * 500
    cut = snippet(text, ["關鍵字"], limit=60)
    assert "關鍵字" in cut and cut.startswith("…") and cut.endswith("…")
    assert snippet(text, ["沒有"], limit=10) == "前" * 10 + "…"


@pytest.fixture
def tool_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ConversationStore:
    store = ConversationStore(tmp_path / "jarvis.db")
    monkeypatch.setattr(server_module, "_conversation_store", lambda: store)
    return store


def test_tools_search_and_delete(tool_store: ConversationStore) -> None:
    turn = tool_store.add("推薦拉麵", "一蘭" + "很好吃" * 200, ["WebSearch"], "desktop", 365)
    found = search_conversations("拉麵")
    assert found["count"] == 1
    [info] = found["turns"]
    assert info["id"] == turn.id and info["user"] == "推薦拉麵"
    assert len(info["answer"]) <= 302 and info["tools"] == ["WebSearch"]
    result = delete_conversations([turn.id])
    assert result["deleted"] == 1 and result["turns"][0]["user"] == "推薦拉麵"
    assert search_conversations("拉麵")["count"] == 0


@pytest.mark.parametrize(
    ("name", "permission"),
    [("search_conversations", "read"), ("delete_conversations", "confirm")],
)
def test_conversation_tools_permission(name: str, permission: str) -> None:
    [tool] = [t for t in asyncio.run(server.list_tools()) if t.name == name]
    assert tool.meta == {"jarvis/permission": permission}
