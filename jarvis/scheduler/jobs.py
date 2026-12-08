"""每日排程（決定紀錄 012）：工作日固定時間執行一次的任務，例如早安簡報。

每天送出過的紀錄存在 jarvis.db 的 daily_runs 表，同一個任務同一天只會執行一次，
重啟 JARVIS 或檢查重疊都不會重送。
"""

import asyncio
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import date, datetime, time
from pathlib import Path

from jarvis.log import log_event

# 兩個 process 同時寫入時，等對方釋放鎖的秒數（與 reminders.py 一致）
_BUSY_TIMEOUT = 5
# 晚於預定時間超過這麼多秒才執行（通常是 JARVIS 當時沒開），不算準時
ON_TIME_WITHIN_S = 60
# 週一到週五（datetime.weekday() 的 0–4）
WEEKDAYS = frozenset(range(5))

_SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_runs (
    job TEXT NOT NULL,
    day TEXT NOT NULL,
    ran REAL NOT NULL,
    PRIMARY KEY (job, day)
)
"""


class DailyRunStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=_BUSY_TIMEOUT, isolation_level=None)
        conn.execute(_SCHEMA)
        return conn

    def claim(self, job: str, day: date, ran: float) -> bool:
        """登記某任務某天已執行；這天已經登記過時回傳 False。"""
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO daily_runs (job, day, ran) VALUES (?, ?, ?)",
                (job, day.isoformat(), ran),
            )
            return cur.rowcount == 1


def due_at(now: datetime, at: time, weekdays: frozenset[int] = WEEKDAYS) -> datetime | None:
    """今天的預定時間已到就回傳它；今天不排程或還沒到回傳 None。

    只看今天：前幾天錯過的不補（簡報內容是當天的，隔天再送沒有意義）。
    """
    if now.weekday() not in weekdays:
        return None
    scheduled = datetime.combine(now.date(), at, tzinfo=now.tzinfo)
    return scheduled if now >= scheduled else None


async def watch_daily(
    job: str,
    at: time | Callable[[], time],
    store: DailyRunStore,
    run: Callable[[datetime, float], None],
    interval_s: float = 5,
    clock: Callable[[], datetime] = datetime.now,
) -> None:
    """每隔 interval_s 秒檢查，工作日到了 at 就執行 run(預定時間, 晚了幾秒)，每天一次。

    at 可以是函式，每次檢查時重新取得，改了設定不用重啟（決定紀錄 027）；
    當天已經執行過就不會因為改時間再送一次。
    """
    while True:
        now = clock()
        scheduled = due_at(now, at() if callable(at) else at)
        if scheduled is not None and await asyncio.to_thread(
            store.claim, job, now.date(), now.timestamp()
        ):
            late_s = (now - scheduled).total_seconds()
            log_event(
                "daily_job_fired",
                job=job,
                scheduled=scheduled.isoformat(timespec="minutes"),
                late_s=round(late_s, 1),
                on_time=late_s <= ON_TIME_WITHIN_S,
            )
            # 通知可能要跑外部程式（Windows 通知約 1 秒），放到執行緒避免卡住對話
            await asyncio.to_thread(run, scheduled, late_s)
        await asyncio.sleep(interval_s)
