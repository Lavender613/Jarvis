import asyncio
import contextlib
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import jarvis.tools.server as server_module
from jarvis.__main__ import notify_reminder
from jarvis.scheduler.notify import toast_xml
from jarvis.scheduler.reminders import (
    MISSED_AFTER_S,
    Reminder,
    ReminderStore,
    Repeat,
    first_due,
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


# 重複提醒（決定紀錄 014）；2026-12-07 是星期一


def _local(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone()


@pytest.mark.parametrize(
    ("rule", "text"),
    [
        (Repeat.daily(), "daily"),
        (Repeat.weekdays(), "weekdays"),
        (Repeat.weekly([4, 2]), "weekly:2,4"),
    ],
)
def test_repeat_encode_decode(rule: Repeat, text: str) -> None:
    assert rule.encode() == text
    assert Repeat.decode(text) == rule


def test_repeat_weekly_rejects_bad_days() -> None:
    for days in ([], [0], [8]):
        with pytest.raises(ValueError):
            Repeat.weekly(days)


def test_repeat_describe() -> None:
    assert Repeat.daily().describe() == "每天"
    assert Repeat.weekdays().describe() == "週一到週五"
    assert Repeat.weekly([2, 4]).describe() == "每週二、四"


@pytest.mark.parametrize(
    ("rule", "after", "expected"),
    [
        (Repeat.daily(), "2026-12-07T08:00", "2026-12-08T08:00"),
        # 週五之後跳過週末
        (Repeat.weekdays(), "2026-12-11T08:00", "2026-12-14T08:00"),
        (Repeat.weekly([3]), "2026-12-07T08:00", "2026-12-09T08:00"),
        # 跨月
        (Repeat.daily(), "2026-12-31T09:00", "2027-01-01T08:00"),
        # 很久以後（JARVIS 關了好幾週）直接跳到下一次
        (Repeat.weekly([1]), "2027-03-03T12:00", "2027-03-08T08:00"),
    ],
)
def test_repeat_next_after(rule: Repeat, after: str, expected: str) -> None:
    base = _local("2026-12-07T08:00")
    assert rule.next_after(base, _local(after)) == _local(expected)


def test_first_due() -> None:
    now = _local("2026-12-07T17:00")
    # 今天的時刻已過，排到明天
    assert first_due(_local("2026-12-07T08:00"), Repeat.daily(), now) == _local("2026-12-08T08:00")
    # 還沒過、星期也符合，就是 at 本身
    assert first_due(_local("2026-12-07T20:00"), Repeat.daily(), now) == _local("2026-12-07T20:00")
    # at 的星期不符合規則（週六），排到下一個工作日
    assert first_due(_local("2026-12-12T08:00"), Repeat.weekdays(), now) == _local(
        "2026-12-14T08:00"
    )


def test_take_due_reschedules_repeat_and_fires_once_after_long_gap(
    store: ReminderStore,
) -> None:
    due = _local("2026-12-07T08:00")
    reminder = store.add("吃藥", due.timestamp(), Repeat.daily())
    # JARVIS 關了三天才開
    now = _local("2026-12-10T09:00").timestamp()
    [fired] = store.take_due(now)
    assert (fired.id, fired.due, fired.repeat) == (reminder.id, due.timestamp(), "daily")
    assert is_missed(fired, now)
    assert store.take_due(now) == []
    [pending] = store.pending()
    assert pending.due_local == _local("2026-12-11T08:00")


def test_cancel_stops_repeat(store: ReminderStore) -> None:
    reminder = store.add("倒垃圾", time.time() - 1, Repeat.weekly([3]))
    assert store.cancel(reminder.id) is not None
    assert store.take_due(time.time() + 30 * 86400) == []


def test_old_database_gets_repeat_column(tmp_path: Path) -> None:
    path = tmp_path / "jarvis.db"
    # 014 之前的資料表沒有 repeat 欄位
    with contextlib.closing(sqlite3.connect(path)) as conn:
        conn.execute(
            "CREATE TABLE reminders (id INTEGER PRIMARY KEY AUTOINCREMENT, message TEXT NOT NULL, "
            "due REAL NOT NULL, created REAL NOT NULL, status TEXT NOT NULL DEFAULT 'pending')"
        )
        conn.execute("INSERT INTO reminders (message, due, created) VALUES ('舊的', 1, 0)")
        conn.commit()
    store = ReminderStore(path)
    [old] = store.pending()
    assert (old.message, old.repeat) == ("舊的", None)
    store.add("新的", time.time() + 60, Repeat.daily())
    assert [r.repeat for r in store.pending()] == [None, "daily"]


def test_set_reminder_repeat_tools(tool_store: ReminderStore) -> None:
    today = datetime.now().date().isoformat()
    daily = set_reminder("吃藥", at=f"{today}T00:00", repeat="daily")
    # 今天 00:00 已過，排到明天
    assert daily["due"].startswith((datetime.now().date() + timedelta(days=1)).isoformat())
    assert daily["repeat"] == "每天 00:00"
    weekly = set_reminder("倒垃圾", at=f"{today}T20:00", repeat="weekly", days=[2, 4])
    assert weekly["repeat"] == "每週二、四 20:00"
    assert _local(weekly["due"]).isoweekday() in {2, 4}
    assert {r["message"] for r in list_reminders()["reminders"]} == {"吃藥", "倒垃圾"}
    assert [r.repeat for r in tool_store.pending() if r.message == "倒垃圾"] == ["weekly:2,4"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"repeat": "daily"},
        {"repeat": "daily", "after_minutes": 5},
        {"repeat": "weekly", "at": "2099-01-01T08:00"},
        {"repeat": "weekly", "at": "2099-01-01T08:00", "days": [0]},
        {"repeat": "daily", "at": "2099-01-01T08:00", "days": [1]},
        {"repeat": "monthly", "at": "2099-01-01T08:00"},
        {"at": "2099-01-01T08:00", "days": [1]},
    ],
)
def test_set_reminder_rejects_bad_repeat(tool_store: ReminderStore, kwargs: dict) -> None:
    with pytest.raises(ValueError):
        set_reminder("x", **kwargs)
    assert tool_store.pending() == []
