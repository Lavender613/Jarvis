"""提醒的儲存與到期檢查（決定紀錄 010、014）。

MCP server（Claude Code 的子 process）負責新增、列出、取消；JARVIS 主程式定時取出到期的提醒並通知。
兩個 process 共用同一個 SQLite 檔。重複提醒到期後不結束，改排到下一次。
"""

import asyncio
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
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
    status TEXT NOT NULL DEFAULT 'pending',
    repeat TEXT
)
"""
_COLUMNS = "id, message, due, created, repeat"

_DAY_NAMES = "一二三四五六日"


@dataclass(frozen=True)
class Repeat:
    """重複規則：在哪幾天（datetime.weekday()，0 是週一）的同一時刻提醒。"""

    days: frozenset[int]

    @classmethod
    def daily(cls) -> "Repeat":
        return cls(frozenset(range(7)))

    @classmethod
    def weekdays(cls) -> "Repeat":
        return cls(frozenset(range(5)))

    @classmethod
    def weekly(cls, iso_days: list[int]) -> "Repeat":
        """iso_days 用 1–7 表示週一到週日。"""
        if not iso_days or any(not 1 <= d <= 7 for d in iso_days):
            raise ValueError(f"星期要用 1（週一）到 7（週日）表示：{iso_days}")
        return cls(frozenset(d - 1 for d in iso_days))

    def encode(self) -> str:
        """存進資料庫的格式：daily、weekdays，或 weekly:1,3（ISO 星期）。"""
        if self == Repeat.daily():
            return "daily"
        if self == Repeat.weekdays():
            return "weekdays"
        return "weekly:" + ",".join(str(d + 1) for d in sorted(self.days))

    @classmethod
    def decode(cls, text: str) -> "Repeat":
        if text == "daily":
            return cls.daily()
        if text == "weekdays":
            return cls.weekdays()
        kind, _, days = text.partition(":")
        if kind != "weekly":
            raise ValueError(f"看不懂的重複規則：{text}")
        return cls.weekly([int(d) for d in days.split(",")])

    def describe(self) -> str:
        if self == Repeat.daily():
            return "每天"
        if self == Repeat.weekdays():
            return "週一到週五"
        return "每週" + "、".join(_DAY_NAMES[d] for d in sorted(self.days))

    def next_after(self, base: datetime, after: datetime) -> datetime:
        """從 base 那天起，找第一個在 after 之後、星期符合的同一時刻。"""
        candidate = base
        # 規則至少有一天，最多往後找 7 天就會符合；after 很久以後時先跳到它附近
        if after - candidate > timedelta(days=1):
            candidate += timedelta(days=(after - candidate).days - 1)
        while candidate <= after or candidate.weekday() not in self.days:
            candidate += timedelta(days=1)
        return candidate


@dataclass(frozen=True)
class Reminder:
    id: int
    message: str
    # Unix 時間（秒）；重複提醒是下一次的時間
    due: float
    created: float
    # 存進資料庫的重複規則（Repeat.encode()）；一次性提醒是 None
    repeat: str | None = None

    @property
    def due_local(self) -> datetime:
        return datetime.fromtimestamp(self.due).astimezone()

    @property
    def repeat_rule(self) -> Repeat | None:
        return None if self.repeat is None else Repeat.decode(self.repeat)


def _ensure_repeat_column(conn: sqlite3.Connection) -> None:
    # 014 之前建立的資料庫沒有 repeat 欄位，補上後舊提醒都當一次性
    columns = {row[1] for row in conn.execute("PRAGMA table_info(reminders)")}
    if "repeat" not in columns:
        conn.execute("ALTER TABLE reminders ADD COLUMN repeat TEXT")


class ReminderStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None：自己用 BEGIN IMMEDIATE 控制交易，避免兩個 process 同時取出同一筆
        conn = sqlite3.connect(self.path, timeout=_BUSY_TIMEOUT, isolation_level=None)
        conn.execute(_SCHEMA)
        _ensure_repeat_column(conn)
        return conn

    def add(self, message: str, due: float, repeat: Repeat | None = None) -> Reminder:
        now = time.time()
        encoded = None if repeat is None else repeat.encode()
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT INTO reminders (message, due, created, repeat) VALUES (?, ?, ?, ?)",
                (message, due, now, encoded),
            )
            assert cur.lastrowid is not None
            return Reminder(cur.lastrowid, message, due, now, encoded)

    def pending(self) -> list[Reminder]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM reminders WHERE status = 'pending' ORDER BY due, id"
            ).fetchall()
        return [Reminder(*row) for row in rows]

    def cancel(self, reminder_id: int) -> Reminder | None:
        """取消還沒送出的提醒（重複提醒整個停掉）；找不到或已送出時回傳 None。"""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM reminders WHERE id = ? AND status = 'pending'",
                (reminder_id,),
            ).fetchone()
            if row is not None:
                conn.execute("UPDATE reminders SET status = 'cancelled' WHERE id = ?", (row[0],))
            conn.execute("COMMIT")
        return Reminder(*row) if row is not None else None

    def take_due(self, now: float) -> list[Reminder]:
        """取出已到期的提醒，同一次到期只會被取出一次。

        一次性提醒標成已送出；重複提醒改排到 now 之後的下一次，
        所以 JARVIS 關了好幾天也只會補送一次。回傳的 due 是這次原本的到期時間。
        """
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM reminders "
                "WHERE status = 'pending' AND due <= ? ORDER BY due, id",
                (now,),
            ).fetchall()
            reminders = [Reminder(*row) for row in rows]
            after = datetime.fromtimestamp(now).astimezone()
            for reminder in reminders:
                rule = reminder.repeat_rule
                if rule is None:
                    conn.execute(
                        "UPDATE reminders SET status = 'done' WHERE id = ?", (reminder.id,)
                    )
                else:
                    next_due = rule.next_after(reminder.due_local, after)
                    conn.execute(
                        "UPDATE reminders SET due = ? WHERE id = ?",
                        (next_due.timestamp(), reminder.id),
                    )
            conn.execute("COMMIT")
        return reminders


def first_due(at: datetime, repeat: Repeat, now: datetime) -> datetime:
    """重複提醒的第一次：at 那天起第一個符合規則、還沒過的時刻。"""
    if at > now and at.weekday() in repeat.days:
        return at
    return repeat.next_after(at, max(at, now))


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
                repeat=reminder.repeat,
            )
            # 通知可能要跑外部程式（Windows 通知約 1 秒），放到執行緒避免卡住對話
            await asyncio.to_thread(notify, reminder, missed)
        await asyncio.sleep(interval_s)
