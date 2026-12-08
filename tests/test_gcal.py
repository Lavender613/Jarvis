import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from googleapiclient.errors import HttpError
from httplib2 import Response

import jarvis.tools.server as server_module
from jarvis.config import Settings
from jarvis.tools import gcal
from jarvis.tools.server import list_events, server

TPE = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 8, 15, 30, tzinfo=TPE)


def test_range_defaults_to_today() -> None:
    span = gcal.resolve_range(None, None, NOW)
    assert span.start == datetime(2026, 12, 8, tzinfo=TPE)
    assert span.end == datetime(2026, 12, 9, tzinfo=TPE)


def test_range_start_date_only_is_that_whole_day() -> None:
    span = gcal.resolve_range("2026-12-10", None, NOW)
    assert span.start.date().isoformat() == "2026-12-10"
    assert span.end - span.start == timedelta(days=1)


def test_range_end_date_includes_that_day() -> None:
    # 週一到週五：end 給週五的日期，要查到週五結束
    span = gcal.resolve_range("2026-12-07", "2026-12-11", NOW)
    assert span.end - span.start == timedelta(days=5)


def test_range_end_time_is_exclusive() -> None:
    span = gcal.resolve_range("2026-12-08T09:00+08:00", "2026-12-08T12:00+08:00", NOW)
    assert span.end - span.start == timedelta(hours=3)


@pytest.mark.parametrize(
    ("start", "end", "message"),
    [
        ("2026-12-10", "2026-12-09", "end 要晚於 start"),
        ("2026-12-01", "2027-01-31", "最多查"),
        ("明天", None, "不是有效"),
    ],
)
def test_range_rejects_bad_input(start: str, end: str | None, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        gcal.resolve_range(start, end, NOW)


def test_parse_timed_event() -> None:
    event = gcal.parse_event(
        {
            "summary": "週會",
            "start": {"dateTime": "2026-12-08T10:00:00+08:00"},
            "end": {"dateTime": "2026-12-08T11:00:00+08:00"},
            "location": "三樓會議室",
        }
    )
    start = datetime.fromisoformat(event["start"])
    assert start == datetime(2026, 12, 8, 10, tzinfo=TPE)
    assert event["title"] == "週會" and event["location"] == "三樓會議室"
    assert event["all_day"] is False and "description" not in event


def test_parse_all_day_event_end_is_last_day() -> None:
    # Google 全天行程的 end 是隔天（不含）
    event = gcal.parse_event(
        {"summary": "出差", "start": {"date": "2026-12-09"}, "end": {"date": "2026-12-11"}}
    )
    assert event == {
        "title": "出差",
        "all_day": True,
        "start_date": "2026-12-09",
        "end_date": "2026-12-10",
    }


def test_parse_event_truncates_description_and_handles_no_title() -> None:
    event = gcal.parse_event(
        {
            "start": {"date": "2026-12-09"},
            "end": {"date": "2026-12-10"},
            "description": "x" * 500,
        }
    )
    assert event["title"] == "（沒有標題）"
    assert len(event["description"]) == gcal.DESCRIPTION_CHARS + 1


class FakeService:
    """模擬 googleapiclient 的 service.events().list(...).execute()。"""

    def __init__(self, items: list[dict[str, Any]] | None = None, error: int | None = None):
        self.items = items or []
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def events(self) -> "FakeService":
        return self

    def list(self, **kwargs: Any) -> "FakeService":
        self.calls.append(kwargs)
        return self

    def execute(self) -> dict[str, Any]:
        if self.error is not None:
            raise HttpError(Response({"status": self.error}), b"{}")
        return {"items": self.items}


def _timed(n: int) -> dict[str, Any]:
    return {
        "summary": f"行程 {n}",
        "start": {"dateTime": "2026-12-08T10:00:00+08:00"},
        "end": {"dateTime": "2026-12-08T11:00:00+08:00"},
    }


def test_list_events_queries_range_and_expands_recurring() -> None:
    service = FakeService([_timed(1)])
    span = gcal.resolve_range(None, None, NOW)
    result = gcal.list_events(service, "primary", span)
    assert result["source"] == "Google 日曆"
    assert [e["title"] for e in result["events"]] == ["行程 1"]
    [call] = service.calls
    assert call["calendarId"] == "primary"
    assert call["singleEvents"] is True and call["orderBy"] == "startTime"
    assert call["timeMin"] == "2026-12-08T00:00:00+08:00"
    assert call["timeMax"] == "2026-12-09T00:00:00+08:00"


def test_list_events_truncates_long_results() -> None:
    service = FakeService([_timed(n) for n in range(gcal.MAX_EVENTS + 1)])
    result = gcal.list_events(service, "primary", gcal.resolve_range(None, None, NOW))
    assert len(result["events"]) == gcal.MAX_EVENTS
    assert "truncated" in result


@pytest.mark.parametrize(
    ("status", "message"),
    [(404, "JARVIS_GOOGLE_CALENDAR_ID"), (401, "重新登入"), (500, "HTTP 500")],
)
def test_list_events_http_errors_are_explained(status: int, message: str) -> None:
    span = gcal.resolve_range(None, None, NOW)
    with pytest.raises(gcal.CalendarError, match=message):
        gcal.list_events(FakeService(error=status), "primary", span)


def test_missing_token_asks_to_login(tmp_path: Path) -> None:
    with pytest.raises(gcal.CalendarError, match=r"python -m jarvis\.tools\.gcal"):
        gcal.load_credentials(tmp_path)


def test_login_without_client_secret_explains(tmp_path: Path) -> None:
    with pytest.raises(gcal.CalendarError, match="google_client_secret.json"):
        gcal.login(tmp_path)


def test_list_events_tool_uses_configured_calendar(monkeypatch: pytest.MonkeyPatch) -> None:
    service = FakeService([_timed(1)])
    settings = Settings(JARVIS_GOOGLE_CALENDAR_ID="family@example.com")  # type: ignore[call-arg]
    monkeypatch.setattr(server_module, "repo_settings", lambda: settings)
    monkeypatch.setattr(server_module, "_calendar_service", lambda _settings: service)
    result = list_events("2026-12-09")
    assert result["events"][0]["title"] == "行程 1"
    assert service.calls[0]["calendarId"] == "family@example.com"


def test_list_events_is_registered_as_read() -> None:
    [tool] = [t for t in asyncio.run(server.list_tools()) if t.name == "list_events"]
    assert tool.meta == {"jarvis/permission": "read"}
