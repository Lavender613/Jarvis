"""Google 日曆（決定紀錄 022）：個人帳號，用官方 Calendar API，目前只讀行程。

登入與 token 在 `jarvis/tools/google_auth.py`（和 Gmail 共用）。
主程式（早安簡報、會議提醒）之後也會直接用這裡的函式，不經過 Claude。
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from google.auth.exceptions import TransportError
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from httplib2 import HttpLib2Error

from jarvis.tools.google_auth import LOGIN_COMMAND, GoogleError, load_credentials

SOURCE = "Google 日曆"

# 一次最多查幾天、回傳幾筆，避免把整年的行程塞進對話
MAX_RANGE_DAYS = 31
MAX_EVENTS = 50
# 描述可能是整封會議邀請，只留開頭
DESCRIPTION_CHARS = 200


class CalendarError(GoogleError):
    """找不到日曆，或 Google 日曆回應錯誤。"""


# 主程式背景查行程時要接住的錯誤：登入或 API 錯誤、連不上網路（httplib2、換 token 時的連線錯誤）
FETCH_ERRORS = (GoogleError, OSError, HttpLib2Error, TransportError)


def calendar_service(data_dir: Path) -> Any:
    """建立 Calendar API 的 service 物件（googleapiclient 沒有型別資訊）。"""
    return build("calendar", "v3", credentials=load_credentials(data_dir), cache_discovery=False)


@dataclass(frozen=True)
class TimeRange:
    start: datetime
    end: datetime


def _parse_point(value: str, name: str) -> tuple[datetime, bool]:
    """解析 ISO 8601 日期或時間，回傳本機時間與「是否只有日期」。"""
    try:
        if len(value.strip()) == 10:
            return datetime.combine(date.fromisoformat(value.strip()), time()).astimezone(), True
        # 沒有時區的時間當成本機時間
        return datetime.fromisoformat(value.strip()).astimezone(), False
    except ValueError as err:
        raise ValueError(f"{name} 不是有效的 ISO 8601 日期或時間：{value}") from err


def resolve_range(start: str | None, end: str | None, now: datetime) -> TimeRange:
    """把工具參數換成查詢範圍。

    start 沒給是今天 0 點；end 沒給是 start 那天結束。end 只給日期時包含那一整天，
    給時間時不包含該時刻。
    """
    if start is None:
        begin = datetime.combine(now.date(), time(), tzinfo=now.tzinfo)
    else:
        begin, _ = _parse_point(start, "start")
    if end is None:
        finish = datetime.combine(begin.date() + timedelta(days=1), time(), tzinfo=begin.tzinfo)
    else:
        finish, date_only = _parse_point(end, "end")
        if date_only:
            finish += timedelta(days=1)
    if finish <= begin:
        raise ValueError("end 要晚於 start")
    if finish - begin > timedelta(days=MAX_RANGE_DAYS):
        raise ValueError(f"一次最多查 {MAX_RANGE_DAYS} 天，請縮小範圍")
    return TimeRange(begin, finish)


def fetch_events(service: Any, calendar_id: str, span: TimeRange) -> list[dict[str, Any]]:
    """向 Google 取範圍內的行程原始資料（重複行程展開成各次、依開始時間排序）。"""
    try:
        response = (
            service.events()
            .list(
                calendarId=calendar_id,
                timeMin=span.start.isoformat(),
                timeMax=span.end.isoformat(),
                singleEvents=True,
                orderBy="startTime",
                maxResults=MAX_EVENTS + 1,
            )
            .execute()
        )
    except HttpError as err:
        status = err.resp.status
        if status == 404:
            raise CalendarError(
                f"找不到日曆「{calendar_id}」，請確認 .env 的 JARVIS_GOOGLE_CALENDAR_ID"
            ) from err
        if status in (401, 403):
            raise CalendarError(
                f"Google 拒絕讀取日曆（HTTP {status}）：請執行 {LOGIN_COMMAND} 重新登入"
            ) from err
        raise CalendarError(f"Google 日曆回應錯誤：HTTP {status}") from err
    items: list[dict[str, Any]] = response.get("items", [])
    return items


def _point(raw: dict[str, Any]) -> tuple[str, bool]:
    # 全天行程只有 date；一般行程有 dateTime（含時區），統一換成本機時間
    if "dateTime" in raw:
        return datetime.fromisoformat(raw["dateTime"]).astimezone().isoformat("T", "minutes"), False
    return raw["date"], True


def parse_event(raw: dict[str, Any]) -> dict[str, Any]:
    """把一筆原始行程整理成回傳給模型的欄位。"""
    start, all_day = _point(raw["start"])
    end, _ = _point(raw["end"])
    event: dict[str, Any] = {"title": raw.get("summary", "（沒有標題）"), "all_day": all_day}
    if all_day:
        # Google 全天行程的 end 是隔天（不含），換成最後一天比較好唸
        last = date.fromisoformat(end) - timedelta(days=1)
        event["start_date"] = start
        event["end_date"] = last.isoformat()
    else:
        event["start"] = start
        event["end"] = end
    if raw.get("location"):
        event["location"] = raw["location"]
    description = (raw.get("description") or "").strip()
    if description:
        if len(description) > DESCRIPTION_CHARS:
            description = description[:DESCRIPTION_CHARS] + "…"
        event["description"] = description
    return event


def list_events(service: Any, calendar_id: str, span: TimeRange) -> dict[str, Any]:
    """查範圍內的行程，整理成工具與主程式共用的結果。"""
    items = fetch_events(service, calendar_id, span)
    result: dict[str, Any] = {
        "source": SOURCE,
        "start": span.start.isoformat("T", "minutes"),
        "end": span.end.isoformat("T", "minutes"),
        "events": [parse_event(item) for item in items[:MAX_EVENTS]],
    }
    if len(items) > MAX_EVENTS:
        result["truncated"] = f"超過 {MAX_EVENTS} 筆，只列出前 {MAX_EVENTS} 筆，請縮小範圍"
    return result


@dataclass(frozen=True)
class AgendaItem:
    """主程式（早安簡報、會議提醒）用的行程；start 是本機時間，全天行程是當天 0 點。"""

    id: str
    title: str
    all_day: bool
    start: datetime
    location: str | None = None


def _declined(raw: dict[str, Any]) -> bool:
    # 別人邀請、自己已經拒絕的行程
    return any(
        a.get("self") and a.get("responseStatus") == "declined" for a in raw.get("attendees", [])
    )


def agenda(service: Any, calendar_id: str, span: TimeRange) -> list[AgendaItem]:
    """查範圍內的行程給主程式用，略過自己已拒絕的，最多 MAX_EVENTS 筆。"""
    result: list[AgendaItem] = []
    for raw in fetch_events(service, calendar_id, span)[:MAX_EVENTS]:
        if _declined(raw):
            continue
        point = raw["start"]
        if "dateTime" in point:
            start, all_day = datetime.fromisoformat(point["dateTime"]).astimezone(), False
        else:
            start = datetime.combine(date.fromisoformat(point["date"]), time()).astimezone()
            all_day = True
        result.append(
            AgendaItem(
                id=raw["id"],
                title=raw.get("summary", "（沒有標題）"),
                all_day=all_day,
                start=start,
                location=raw.get("location") or None,
            )
        )
    return result
