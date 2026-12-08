import asyncio
import contextlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from httplib2 import ServerNotFoundError

from jarvis.__main__ import notify_meeting
from jarvis.scheduler.briefing import briefing_agenda, describe_agenda
from jarvis.scheduler.meetings import MeetingAlertStore, due_alerts, watch_meetings
from jarvis.tools import gcal
from jarvis.tools.gcal import AgendaItem
from jarvis.tools.google_auth import GoogleError

TPE = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 8, 9, 50, tzinfo=TPE)
LEAD = timedelta(minutes=10)


def _item(event_id: str, hh: int, mm: int = 0, **kwargs: Any) -> AgendaItem:
    start = datetime(2026, 12, 8, hh, mm, tzinfo=TPE)
    return AgendaItem(id=event_id, title=kwargs.pop("title", f"行程 {event_id}"), start=start,
                      all_day=kwargs.pop("all_day", False), **kwargs)  # fmt: skip


# --- gcal.agenda ---


class FakeService:
    def __init__(self, items: list[dict[str, Any]]):
        self.items = items

    def events(self) -> "FakeService":
        return self

    def list(self, **kwargs: Any) -> "FakeService":
        return self

    def execute(self) -> dict[str, Any]:
        return {"items": self.items}


def test_agenda_skips_declined_and_parses_all_day() -> None:
    raw = [
        {
            "id": "a",
            "summary": "出差",
            "start": {"date": "2026-12-08"},
            "end": {"date": "2026-12-09"},
        },
        {
            "id": "b",
            "summary": "週會",
            "location": "三樓",
            "start": {"dateTime": "2026-12-08T10:00:00+08:00"},
            "end": {"dateTime": "2026-12-08T11:00:00+08:00"},
        },
        {
            "id": "c",
            "summary": "已拒絕",
            "start": {"dateTime": "2026-12-08T14:00:00+08:00"},
            "end": {"dateTime": "2026-12-08T15:00:00+08:00"},
            "attendees": [
                {"email": "me@example.com", "self": True, "responseStatus": "declined"},
                {"email": "boss@example.com", "responseStatus": "accepted"},
            ],
        },
    ]
    span = gcal.resolve_range(None, None, NOW)
    items = gcal.agenda(FakeService(raw), "primary", span)
    assert [i.id for i in items] == ["a", "b"]
    assert items[0].all_day and items[0].start.date().isoformat() == "2026-12-08"
    assert items[1].start == datetime(2026, 12, 8, 10, tzinfo=TPE)
    assert items[1].location == "三樓" and items[0].location is None


# --- 早安簡報的行程段 ---


def test_describe_agenda_all_day_first() -> None:
    items = [
        _item("b", 14),
        _item("a", 0, title="出差", all_day=True),
        _item("c", 9, location="三樓"),
    ]
    assert (
        describe_agenda(items) == "今天有 3 個行程：\n全天 出差\n09:00 行程 c（三樓）\n14:00 行程 b"
    )
    assert describe_agenda([]) == "今天沒有行程。"


def test_briefing_agenda_reports_problem_instead_of_failing() -> None:
    def not_logged_in() -> list[AgendaItem]:
        raise GoogleError("還沒登入 Google")

    assert briefing_agenda(not_logged_in) == "行程：暫時查不到（還沒登入 Google）。"


# --- 提醒時機 ---


def test_due_alerts_window() -> None:
    items = [
        _item("now", 10),  # 10:00 開始，09:50 正好進入提醒時間
        _item("later", 10, 1),  # 還沒到
        _item("started", 9, 45),  # 已經開始，不補送
        _item("allday", 0, all_day=True),
    ]
    assert [i.id for i in due_alerts(items, NOW, LEAD)] == ["now"]


def test_store_claims_each_start_once(tmp_path: Path) -> None:
    store = MeetingAlertStore(tmp_path / "jarvis.db")
    start = datetime(2026, 12, 8, 10, tzinfo=TPE)
    assert store.claim("a", start, 0.0)
    assert not store.claim("a", start, 1.0)
    # 行程改了時間算新的一次
    assert store.claim("a", start + timedelta(hours=1), 2.0)


class Clock:
    def __init__(self, now: datetime):
        self.now = now

    def __call__(self) -> datetime:
        return self.now


async def _run_watch(
    fetch: Any,
    store: MeetingAlertStore,
    clock: Clock,
    steps: list[timedelta],
) -> tuple[list[tuple[str, float]], list[str]]:
    """每一步把時鐘往前推，跑一輪檢查。"""
    alerts: list[tuple[str, float]] = []
    errors: list[str] = []
    task = asyncio.create_task(
        watch_meetings(
            fetch,
            store,
            lambda item, left: alerts.append((item.id, left)),
            errors.append,
            lead_minutes=10,
            fetch_interval_s=300,
            check_interval_s=0.01,
            clock=clock,
        )
    )
    for step in steps:
        clock.now += step
        await asyncio.sleep(0.05)
    # notify 在執行緒裡跑，取消前等它做完
    await asyncio.sleep(0.2)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    return alerts, errors


def test_watch_alerts_once_and_survives_restart(tmp_path: Path) -> None:
    store = MeetingAlertStore(tmp_path / "jarvis.db")
    calls: list[tuple[datetime, datetime]] = []

    def fetch(start: datetime, end: datetime) -> list[AgendaItem]:
        calls.append((start, end))
        return [_item("a", 10), _item("b", 11)]

    clock = Clock(NOW - timedelta(minutes=1))
    alerts, errors = asyncio.run(
        _run_watch(fetch, store, clock, [timedelta(0), LEAD / 10, LEAD / 10])
    )
    assert [a for a, _ in alerts] == ["a"] and errors == []
    assert 8 <= alerts[0][1] <= 10
    # 查詢範圍涵蓋到下次查詢後的提醒時間
    assert calls[0][1] - calls[0][0] >= LEAD + timedelta(minutes=5)
    # 重啟後同一個行程不重送
    again, _ = asyncio.run(
        _run_watch(fetch, store, Clock(NOW + timedelta(minutes=2)), [timedelta(0)])
    )
    assert again == []


def test_watch_reports_same_error_once_and_keeps_running(tmp_path: Path) -> None:
    store = MeetingAlertStore(tmp_path / "jarvis.db")
    results: list[Exception | list[AgendaItem]] = [
        ServerNotFoundError("連不上"),
        ServerNotFoundError("連不上"),
        [_item("a", 10)],
    ]

    def fetch(start: datetime, end: datetime) -> list[AgendaItem]:
        result = results.pop(0) if len(results) > 1 else results[0]
        if isinstance(result, Exception):
            raise result
        return result

    clock = Clock(NOW - timedelta(minutes=10))
    # 每步超過查詢間隔，三步各查一次：兩次失敗、第三次成功並提醒
    step = timedelta(minutes=5, seconds=1)
    alerts, errors = asyncio.run(_run_watch(fetch, store, clock, [timedelta(0), step, step]))
    assert errors == ["連不上"]
    assert [a for a, _ in alerts] == ["a"]


def test_notify_meeting_survives_toast_failure(capsys: pytest.CaptureFixture[str]) -> None:
    def failing_toast(title: str, body: str) -> None:
        raise RuntimeError("通知失敗")

    notify_meeting(_item("a", 10, title="週會", location="三樓"), 9.6, failing_toast)
    out = capsys.readouterr().out
    assert "[行程提醒 10:00] 週會（約 10 分鐘後開始）" in out
    assert "地點：三樓" in out and "通知失敗" in out
