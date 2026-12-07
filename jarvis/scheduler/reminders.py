"""提醒的儲存與到期檢查（決定紀錄 010）。

MCP server（Claude Code 的子 process）負責新增、列出、取消；JARVIS 主程式定時取出到期的提醒並通知。
兩個 process 共用同一個 SQLite 檔。
"""

import asyncio
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from jarvis.log import log_event

DB_FILE = "jarvis.db"
# 兩個 process 同時寫入時，等對方釋放鎖的秒數
_BUSY_TIMEOUT = 5
# 到期超過這麼多秒才送出的（通常是 JARVIS 當時沒開），算錯過的提醒
MISSED_AFTER_S = 60

_SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message TEXT NOT NULL,
    due REAL NOT NULL,
    created REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
)
"""


@dataclass(frozen=True)
class Reminder:
    id: int
    message: str
    # Unix 時間（秒）
    due: float
    created: float

    @property
    def due_local(self) -> datetime:
        return datetime.fromtimestamp(self.due).astimezone()


class ReminderStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None：自己用 BEGIN IMMEDIATE 控制交易，避免兩個 process 同時取出同一筆
        conn = sqlite3.connect(self.path, timeout=_BUSY_TIMEOUT, isolation_level=None)
        conn.execute(_SCHEMA)
        return conn

    def add(self, message: str, due: float) -> Reminder:
        now = time.time()
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT INTO reminders (message, due, created) VALUES (?, ?, ?)",
                (message, due, now),
            )
            assert cur.lastrowid is not None
            return Reminder(cur.lastrowid, message, due, now)

    def pending(self) -> list[Reminder]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT id, message, due, created FROM reminders "
                "WHERE status = 'pending' ORDER BY due, id"
            ).fetchall()
        return [Reminder(*row) for row in rows]

    def cancel(self, reminder_id: int) -> Reminder | None:
        """取消還沒送出的提醒；找不到或已送出時回傳 None。"""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT id, message, due, created FROM reminders "
                "WHERE id = ? AND status = 'pending'",
                (reminder_id,),
            ).fetchone()
            if row is not None:
                conn.execute("UPDATE reminders SET status = 'cancelled' WHERE id = ?", (row[0],))
            conn.execute("COMMIT")
        return Reminder(*row) if row is not None else None

    def take_due(self, now: float) -> list[Reminder]:
        """取出已到期的提醒並標成已送出，同一筆只會被取出一次。"""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT id, message, due, created FROM reminders "
                "WHERE status = 'pending' AND due <= ? ORDER BY due, id",
                (now,),
            ).fetchall()
            conn.executemany(
                "UPDATE reminders SET status = 'done' WHERE id = ?", [(row[0],) for row in rows]
            )
            conn.execute("COMMIT")
        return [Reminder(*row) for row in rows]


def is_missed(reminder: Reminder, now: float) -> bool:
    return now - reminder.due > MISSED_AFTER_S


async def watch_reminders(
    store: ReminderStore,
    notify: Callable[[Reminder, bool], None],
    interval_s: float = 5,
) -> None:
    """每隔 interval_s 秒取出到期的提醒，交給 notify(提醒, 是否錯過)。"""
    while True:
        now = time.time()
        for reminder in await asyncio.to_thread(store.take_due, now):
            missed = is_missed(reminder, now)
            log_event(
                "reminder_fired",
                id=reminder.id,
                missed=missed,
                late_s=round(now - reminder.due, 1),
            )
            # 通知可能要跑外部程式（Windows 通知約 1 秒），放到執行緒避免卡住對話
            await asyncio.to_thread(notify, reminder, missed)
        await asyncio.sleep(interval_s)
