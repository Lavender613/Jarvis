import asyncio
import contextlib
import time
from pathlib import Path

import pytest

import jarvis.tools.server as server_module
from jarvis.__main__ import notify_reminder
from jarvis.scheduler.notify import toast_xml
from jarvis.scheduler.reminders import (
    MISSED_AFTER_S,
    Reminder,
    ReminderStore,
    is_missed,
    watch_reminders,
)
from jarvis.tools.server import cancel_reminder, list_reminders, server, set_reminder


@pytest.fixture
def store(tmp_path: Path) -> ReminderStore:
    return ReminderStore(tmp_path / "data" / "jarvis.db")


@pytest.fixture
def tool_store(monkeypatch: pytest.MonkeyPatch, store: ReminderStore) -> ReminderStore:
    """讓 MCP 工具寫到暫存資料庫。"""
    monkeypatch.setattr(server_module, "_reminder_store", lambda: store)
    return store


def test_store_add_and_pending_sorted_by_due(store: ReminderStore) -> None:
    later = store.add("晚的", time.time() + 600)
    sooner = store.add("早的", time.time() + 60)
    assert [r.id for r in store.pending()] == [sooner.id, later.id]


def test_take_due_returns_each_reminder_once(store: ReminderStore) -> None:
    now = time.time()
    due = store.add("到了", now - 1)
    store.add("還沒", now + 600)
    assert [r.id for r in store.take_due(now)] == [due.id]
    assert store.take_due(now) == []
    assert [r.message for r in store.pending()] == ["還沒"]


def test_cancel(store: ReminderStore) -> None:
    reminder = store.add("取消我", time.time() + 60)
    assert store.cancel(reminder.id) == reminder
    assert store.pending() == []
    # 已取消、已送出或不存在的都回傳 None
    assert store.cancel(reminder.id) is None
    assert store.cancel(999) is None
    fired = store.add("已送出", time.time() - 1)
    store.take_due(time.time())
    assert store.cancel(fired.id) is None


def test_is_missed() -> None:
    reminder = Reminder(1, "x", due=1000.0, created=0.0)
    assert not is_missed(reminder, 1000 + MISSED_AFTER_S)
    assert is_missed(reminder, 1000 + MISSED_AFTER_S + 1)


def test_watch_reminders_notifies_due_and_missed(store: ReminderStore) -> None:
    now = time.time()
    store.add("剛到", now - 1)
    store.add("JARVIS 沒開時到期", now - 3600)
    store.add("還沒", now + 600)
    calls: list[tuple[str, bool]] = []

    async def run_once() -> None:
        task = asyncio.create_task(
            watch_reminders(store, lambda r, missed: calls.append((r.message, missed)), 0.01)
        )
        await asyncio.sleep(0.2)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    asyncio.run(run_once())
    assert sorted(calls) == [("JARVIS 沒開時到期", True), ("剛到", False)]


def test_set_reminder_after_minutes(tool_store: ReminderStore) -> None:
    result = set_reminder("休息", after_minutes=25)
    [pending] = tool_store.pending()
    assert result["id"] == pending.id
    assert abs(pending.due - (time.time() + 25 * 60)) < 5


def test_set_reminder_at_local_time(tool_store: ReminderStore) -> None:
    result = set_reminder("開會", at="2099-01-02T09:30")
    [pending] = tool_store.pending()
    assert pending.due_local.strftime("%Y-%m-%d %H:%M") == "2099-01-02 09:30"
    assert result["due"].startswith("2099-01-02T09:30")


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"after_minutes": 5, "at": "2099-01-01T00:00"},
        {"after_minutes": 0},
        {"at": "明天早上"},
        {"at": "2000-01-01T00:00"},
    ],
)
def test_set_reminder_rejects_bad_time(tool_store: ReminderStore, kwargs: dict) -> None:
    with pytest.raises(ValueError):
        set_reminder("x", **kwargs)
    assert tool_store.pending() == []


def test_set_reminder_rejects_empty_message(tool_store: ReminderStore) -> None:
    with pytest.raises(ValueError):
        set_reminder("  ", after_minutes=5)


def test_list_and_cancel_tools(tool_store: ReminderStore) -> None:
    first = set_reminder("一", after_minutes=10)
    set_reminder("二", after_minutes=20)
    assert [r["message"] for r in list_reminders()["reminders"]] == ["一", "二"]
    assert cancel_reminder(first["id"])["status"] == "cancelled"
    assert cancel_reminder(first["id"])["status"] == "not_found"
    assert [r["message"] for r in list_reminders()["reminders"]] == ["二"]


@pytest.mark.parametrize(
    ("name", "permission"),
    [("set_reminder", "reversible"), ("list_reminders", "read"), ("cancel_reminder", "reversible")],
)
def test_reminder_tools_permission(name: str, permission: str) -> None:
    [tool] = [t for t in asyncio.run(server.list_tools()) if t.name == name]
    assert tool.meta == {"jarvis/permission": permission}


def test_toast_xml_escapes_content() -> None:
    xml = toast_xml("JARVIS 提醒", "<b>A & B</b>")
    assert "&lt;b&gt;A &amp; B&lt;/b&gt;" in xml
    assert "<b>" not in xml


def test_notify_reminder_prints_and_toasts(capsys: pytest.CaptureFixture[str]) -> None:
    toasts: list[tuple[str, str]] = []
    reminder = Reminder(1, "休息", due=time.time(), created=0.0)
    notify_reminder(reminder, False, lambda title, body: toasts.append((title, body)))
    assert "休息" in capsys.readouterr().out
    assert toasts and toasts[0][1] == "休息"


def test_notify_reminder_reports_toast_failure(capsys: pytest.CaptureFixture[str]) -> None:
    def broken(_title: str, _body: str) -> None:
        raise RuntimeError("壞掉")

    reminder = Reminder(1, "休息", due=time.time() - 3600, created=0.0)
    notify_reminder(reminder, True, broken)
    out = capsys.readouterr().out
    assert "錯過的提醒" in out and "休息" in out
    assert "Windows 通知失敗：壞掉" in out
