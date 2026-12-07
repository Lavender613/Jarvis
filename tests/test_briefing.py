import asyncio
import contextlib
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest

from jarvis.__main__ import notify_briefing
from jarvis.scheduler.briefing import compose_briefing
from jarvis.scheduler.jobs import DailyRunStore, due_at, watch_daily
from jarvis.scheduler.reminders import Reminder, ReminderStore

# 2026-12-07 是星期一
MONDAY = date(2026, 12, 7)
AT = time(8, 0)


def _at(day: date, hh: int, mm: int = 0) -> datetime:
    return datetime.combine(day, time(hh, mm))


@pytest.fixture
def runs(tmp_path: Path) -> DailyRunStore:
    return DailyRunStore(tmp_path / "data" / "jarvis.db")


def test_due_at_weekday_before_and_after() -> None:
    assert due_at(_at(MONDAY, 7, 59), AT) is None
    assert due_at(_at(MONDAY, 8), AT) == _at(MONDAY, 8)
    # 錯過時間後當天啟動，仍回傳今天的預定時間（補送）
    assert due_at(_at(MONDAY, 15, 30), AT) == _at(MONDAY, 8)


def test_due_at_skips_weekend() -> None:
    saturday = MONDAY + timedelta(days=5)
    assert due_at(_at(saturday, 9), AT) is None
    assert due_at(_at(saturday + timedelta(days=1), 9), AT) is None


def test_claim_once_per_day(runs: DailyRunStore) -> None:
    assert runs.claim("job", MONDAY, 0)
    assert not runs.claim("job", MONDAY, 1)
    assert runs.claim("job", MONDAY + timedelta(days=1), 2)
    assert runs.claim("other", MONDAY, 3)


def _run_watch(runs: DailyRunStore, clock_values: list[datetime]) -> list[tuple[datetime, float]]:
    """讓 watch_daily 依序看到 clock_values 的時間，回傳 run 被呼叫的參數。"""
    calls: list[tuple[datetime, float]] = []
    ticks = iter(clock_values)
    last = clock_values[-1]

    async def main() -> None:
        task = asyncio.create_task(
            watch_daily(
                "job",
                AT,
                runs,
                lambda scheduled, late_s: calls.append((scheduled, late_s)),
                interval_s=0.01,
                clock=lambda: next(ticks, last),
            )
        )
        await asyncio.sleep(0.3)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    asyncio.run(main())
    return calls


def test_watch_daily_runs_once_when_time_arrives(runs: DailyRunStore) -> None:
    calls = _run_watch(runs, [_at(MONDAY, 7, 59), _at(MONDAY, 8, 0), _at(MONDAY, 8, 1)])
    assert calls == [(_at(MONDAY, 8), 0.0)]


def test_watch_daily_late_start_reports_delay(runs: DailyRunStore) -> None:
    calls = _run_watch(runs, [_at(MONDAY, 9, 30)])
    assert calls == [(_at(MONDAY, 8), 90 * 60.0)]
    # 重啟 JARVIS 後同一天不再送
    assert _run_watch(runs, [_at(MONDAY, 10)]) == []


def _reminder(rid: int, message: str, due: datetime) -> Reminder:
    return Reminder(rid, message, due.astimezone().timestamp(), created=0.0)


def test_compose_briefing_lists_only_upcoming_today() -> None:
    now = _at(MONDAY, 8).astimezone()
    reminders = [
        _reminder(1, "已經過了", _at(MONDAY, 7)),
        _reminder(2, "開會", _at(MONDAY, 9, 30)),
        _reminder(3, "喝水", _at(MONDAY, 15)),
        _reminder(4, "明天的", _at(MONDAY + timedelta(days=1), 9)),
    ]
    assert compose_briefing(now, reminders) == (
        "早安。今天是 12 月 7 日，星期一。\n今天有 2 個提醒：\n09:30 開會\n15:00 喝水"
    )


def test_compose_briefing_without_reminders() -> None:
    now = _at(MONDAY + timedelta(days=6), 8).astimezone()
    assert compose_briefing(now, []) == "早安。今天是 12 月 13 日，星期日。\n今天沒有提醒。"


def test_notify_briefing_marks_late_and_survives_toast_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = ReminderStore(tmp_path / "jarvis.db")
    titles: list[str] = []

    def failing_toast(title: str, body: str) -> None:
        titles.append(title)
        raise RuntimeError("通知失敗")

    notify_briefing(_at(MONDAY, 8), 0.0, store, failing_toast)
    notify_briefing(_at(MONDAY, 8), 90 * 60.0, store, failing_toast)
    assert titles == ["JARVIS 早安簡報", "JARVIS 早安簡報（原定 08:00，晚了 90 分鐘）"]
    assert "早安。今天是" in capsys.readouterr().out
