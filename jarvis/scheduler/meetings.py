"""會議前提醒（決定紀錄 024）：行事曆上有時間的行程，開始前 N 分鐘通知，不經過 Claude。

每 5 分鐘向 Google 日曆取接下來一段時間的行程，每 5 秒對照手上的清單看有沒有該提醒的，
提醒的時間不受查詢間隔影響。提醒過的「行程 id ＋ 開始時間」存在 jarvis.db 的
meeting_alerts 表，重啟不會重送；行程改了時間算新的一次。已經開始的行程不補送。
"""

import asyncio
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from jarvis.log import log_event
from jarvis.tools.gcal import FETCH_ERRORS, AgendaItem

# 兩個 process 同時寫入時，等對方釋放鎖的秒數（與 reminders.py 一致）
_BUSY_TIMEOUT = 5
# 晚於預定提醒時間超過這麼多秒才送出（通常是 JARVIS 當時沒開），不算準時（同 jobs.py）
ON_TIME_WITHIN_S = 60
FETCH_INTERVAL_S = 5 * 60
CHECK_INTERVAL_S = 5

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meeting_alerts (
    event_id TEXT NOT NULL,
    start TEXT NOT NULL,
    alerted REAL NOT NULL,
    PRIMARY KEY (event_id, start)
)
"""

Fetch = Callable[[datetime, datetime], list[AgendaItem]]


class MeetingAlertStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=_BUSY_TIMEOUT, isolation_level=None)
        conn.execute(_SCHEMA)
        return conn

    def claim(self, event_id: str, start: datetime, alerted: float) -> bool:
        """登記某行程（這個開始時間）已提醒；登記過時回傳 False。"""
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO meeting_alerts (event_id, start, alerted) VALUES (?, ?, ?)",
                (event_id, start.isoformat(), alerted),
            )
            return cur.rowcount == 1


def due_alerts(items: Sequence[AgendaItem], now: datetime, lead: timedelta) -> list[AgendaItem]:
    """進入提醒時間、還沒開始的行程（全天行程不提醒）。"""
    return [i for i in items if not i.all_day and i.start - lead <= now < i.start]


async def watch_meetings(
    fetch: Fetch,
    store: MeetingAlertStore,
    notify: Callable[[AgendaItem, float], None],
    report_error: Callable[[str], None],
    lead_minutes: float | Callable[[], float],
    fetch_interval_s: float = FETCH_INTERVAL_S,
    check_interval_s: float = CHECK_INTERVAL_S,
    clock: Callable[[], datetime] = lambda: datetime.now().astimezone(),
) -> None:
    """定時查行程，進入提醒時間就呼叫 notify(行程, 還剩幾分鐘)，每個行程只提醒一次。

    查不到時保留上一次的清單、下一輪再試；同樣的錯誤只回報一次（report_error），避免洗畫面。
    lead_minutes 可以是函式，每次檢查時重新取得，改了設定不用重啟（決定紀錄 027）。
    """
    items: list[AgendaItem] = []
    last_fetch: datetime | None = None
    last_error: str | None = None
    while True:
        now = clock()
        lead = timedelta(minutes=lead_minutes() if callable(lead_minutes) else lead_minutes)
        if last_fetch is None or (now - last_fetch).total_seconds() >= fetch_interval_s:
            last_fetch = now
            # 多查一個查詢間隔，下次查詢前開始提醒的行程都在清單裡
            until = now + lead + timedelta(seconds=fetch_interval_s) + timedelta(minutes=1)
            try:
                items = await asyncio.to_thread(fetch, now, until)
            except FETCH_ERRORS as err:
                message = str(err)
                if message != last_error:
                    log_event("meeting_fetch_failed", error=message)
                    report_error(message)
                last_error = message
            else:
                if last_error is not None:
                    log_event("meeting_fetch_recovered")
                last_error = None
        for item in due_alerts(items, now, lead):
            if not await asyncio.to_thread(store.claim, item.id, item.start, now.timestamp()):
                continue
            late_s = (now - (item.start - lead)).total_seconds()
            log_event(
                "meeting_alert",
                event_id=item.id,
                start=item.start.isoformat(timespec="minutes"),
                late_s=round(late_s, 1),
                on_time=late_s <= ON_TIME_WITHIN_S,
            )
            minutes_left = (item.start - now).total_seconds() / 60
            # 通知可能要跑外部程式（Windows 通知約 1 秒），放到執行緒避免卡住對話
            await asyncio.to_thread(notify, item, minutes_left)
        await asyncio.sleep(check_interval_s)
