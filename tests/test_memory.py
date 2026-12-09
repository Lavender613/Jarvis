import asyncio
from pathlib import Path

import pytest

import jarvis.tools.server as server_module
from jarvis.memory.context import (
    EMPTY_NOTE,
    MAX_CONTEXT_CHARS,
    UPDATED_NOTE,
    build_context,
    capacity_note,
    with_memory,
)
from jarvis.memory.store import MAX_CHARS, MemoryStore
from jarvis.tools.server import forget, list_memories, remember, server


@pytest.fixture
def store(tmp_path: Path) -> MemoryStore:
    return MemoryStore(tmp_path / "jarvis.db")


def test_add_and_list_in_order(store: MemoryStore) -> None:
    first = store.add("使用者喝咖啡不加糖")
    second = store.add("  使用者的公司在\n內湖  ")
    assert second.text == "使用者的公司在 內湖"
    assert [m.id for m in store.all()] == [first.id, second.id]


@pytest.mark.parametrize("text", ["", "   ", "字" * (MAX_CHARS + 1)])
def test_add_rejects_empty_or_too_long(store: MemoryStore, text: str) -> None:
    with pytest.raises(ValueError):
        store.add(text)
    assert store.all() == []


def test_delete_removes_only_given_ids(store: MemoryStore) -> None:
    a = store.add("甲")
    b = store.add("乙")
    deleted = store.delete([a.id, 999])
    assert [m.text for m in deleted] == ["甲"]
    assert [m.id for m in store.all()] == [b.id]
    assert store.delete([]) == []


def test_deleted_text_not_left_in_file(store: MemoryStore) -> None:
    secret = "使用者的暗號是藍色鸚鵡一二三"
    memory = store.add(secret)
    store.delete([memory.id])
    assert secret.encode("utf-8") not in store.path.read_bytes()


@pytest.fixture
def tool_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MemoryStore:
    store = MemoryStore(tmp_path / "jarvis.db")
    monkeypatch.setattr(server_module, "_memory_store", lambda: store)
    return store


def test_tools_remember_list_forget(tool_store: MemoryStore) -> None:
    saved = remember("使用者喜歡簡短的回答")
    assert saved["status"] == "remembered"
    assert list_memories()["memories"] == [
        {"id": saved["id"], "text": "使用者喜歡簡短的回答", "created": saved["created"]}
    ]
    result = forget([saved["id"], 42])
    assert [m["text"] for m in result["forgotten"]] == ["使用者喜歡簡短的回答"]
    assert result["not_found"] == [42]
    assert list_memories()["memories"] == []


@pytest.mark.parametrize(
    ("name", "permission"),
    [("remember", "reversible"), ("list_memories", "read"), ("forget", "confirm")],
)
def test_memory_tools_permission(name: str, permission: str) -> None:
    [tool] = [t for t in asyncio.run(server.list_tools()) if t.name == name]
    assert tool.meta == {"jarvis/permission": permission}


def test_build_context_none_without_memories() -> None:
    assert build_context([]) is None


def test_build_context_lists_ids_oldest_first(store: MemoryStore) -> None:
    store.add("甲")
    store.add("乙")
    context = build_context(store.all())
    assert context is not None
    assert context.index("[1] 甲") < context.index("[2] 乙")


def test_build_context_keeps_newest_when_too_long(store: MemoryStore) -> None:
    for i in range(80):
        store.add(f"{i:03d}" + "字" * 150)
    context = build_context(store.all())
    assert context is not None
    assert len(context) <= MAX_CONTEXT_CHARS
    assert "[80] 079" in context
    assert "[1] 000" not in context
    assert "list_memories" in context


def test_capacity_note_quiet_until_near_full(store: MemoryStore) -> None:
    store.add("使用者喝咖啡不加糖")
    assert capacity_note(store.all()) is None
    for i in range(45):
        store.add(f"{i:03d}" + "字" * 150)
    note = capacity_note(store.all())
    assert note is not None and "快滿" in note


def test_capacity_note_counts_omitted(store: MemoryStore) -> None:
    for i in range(80):
        store.add(f"{i:03d}" + "字" * 150)
    context = build_context(store.all())
    assert context is not None
    omitted = int(context.rsplit("還有 ", 1)[1].split(" 條")[0])
    note = capacity_note(store.all())
    assert note is not None and f"最舊的 {omitted} 條不會自動帶入" in note


def test_remember_returns_note_only_when_near_full(tool_store: MemoryStore) -> None:
    assert "note" not in remember("使用者喜歡簡短的回答")
    for i in range(60):
        tool_store.add(f"{i:03d}" + "字" * 150)
    assert "note" in remember("使用者週末睡到十點")


def test_with_memory() -> None:
    assert with_memory(None, "你好") == "你好"
    assert with_memory("記憶", "你好") == "記憶\n\n使用者說：你好"
    assert with_memory("記憶", "你好", updated=True) == f"{UPDATED_NOTE}\n記憶\n\n使用者說：你好"
    assert with_memory(None, "你好", updated=True) == f"{EMPTY_NOTE}\n\n使用者說：你好"
