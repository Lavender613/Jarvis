"""簡易早安簡報（決定紀錄 012）：主程式自己組內容，不經過 Claude。

目前內容：日期、星期、預設縣市的天氣（決定紀錄 009）、今天的行程（決定紀錄 024）、今天還沒到的提醒。
"""

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from jarvis.log import log_event
from jarvis.scheduler.reminders import Reminder
from jarvis.tools.gcal import FETCH_ERRORS, AgendaItem
from jarvis.tools.weather import WeatherError, fetch_forecast, match_county, parse_forecast

JOB_NAME = "morning_briefing"
_WEEKDAY_NAMES = "一二三四五六日"

Fetch = Callable[[str, str], dict[str, Any]]


def describe_weather(county: str, periods: Sequence[dict[str, Any]], now: datetime) -> str:
    """取目前所在的預報時段（08:00 送出時是今天 06–18 時），組成一行天氣。"""
    current = next((p for p in periods if datetime.fromisoformat(p["end"]) > now), None)
    if current is None:
        return f"天氣：{county}目前沒有預報資料。"
    start = datetime.fromisoformat(current["start"])
    end = datetime.fromisoformat(current["end"])
    line = (
        f"天氣（{county} {start:%H}–{end:%H} 時）：{current['weather']}，"
        f"{current['temp_min']}～{current['temp_max']} 度"
    )
    if current.get("rain_chance") is not None:
        line += f"，降雨機率 {current['rain_chance']}%"
    return line + "。"


def briefing_weather(
    location: str, api_key: str | None, now: datetime, fetch: Fetch = fetch_forecast
) -> str:
    """查預設縣市的天氣；查不到時回傳原因，簡報照樣送出。"""
    if api_key is None:
        return "天氣：還沒設定 JARVIS_CWA_API_KEY，查不到。"
    matches = match_county(location)
    if len(matches) != 1:
        return f"天氣：JARVIS_HOME_LOCATION「{location}」對不到單一縣市，查不到。"
    [county] = matches
    try:
        periods = parse_forecast(fetch(county, api_key), county)
    except (WeatherError, OSError) as err:
        log_event("briefing_weather_failed", error=str(err))
        return f"天氣：暫時查不到（{err}）。"
    return describe_weather(county, periods, now)


def describe_agenda(items: Sequence[AgendaItem]) -> str:
    """把今天的行程組成幾行：全天的在前，其餘依開始時間。"""
    if not items:
        return "今天沒有行程。"
    lines = [f"今天有 {len(items)} 個行程："]
    for item in sorted(items, key=lambda i: (not i.all_day, i.start)):
        when = "全天" if item.all_day else f"{item.start:%H:%M}"
        where = f"（{item.location}）" if item.location else ""
        lines.append(f"{when} {item.title}{where}")
    return "\n".join(lines)


def briefing_agenda(fetch: Callable[[], list[AgendaItem]]) -> str:
    """查今天的行程；查不到（還沒登入、連不上）時回傳原因，簡報照樣送出。"""
    try:
        items = fetch()
    except FETCH_ERRORS as err:
        log_event("briefing_agenda_failed", error=str(err))
        return f"行程：暫時查不到（{err}）。"
    return describe_agenda(items)


def compose_briefing(
    now: datetime, reminders: Sequence[Reminder], weather: str, agenda: str
) -> str:
    """組出簡報文字；reminders 傳所有待送的提醒，這裡只挑今天、還沒到的。"""
    lines = [f"早安。今天是 {now.month} 月 {now.day} 日，星期{_WEEKDAY_NAMES[now.weekday()]}。"]
    lines.append(weather)
    lines.append(agenda)
    today = [r for r in reminders if r.due >= now.timestamp() and r.due_local.date() == now.date()]
    if today:
        lines.append(f"今天有 {len(today)} 個提醒：")
        lines += [f"{r.due_local:%H:%M} {r.message}" for r in today]
    else:
        lines.append("今天沒有提醒。")
    return "\n".join(lines)
