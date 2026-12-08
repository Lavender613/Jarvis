"""長期記憶的儲存（決定紀錄 021）。

MCP server 寫入、列出、刪除；每輪對話由 UserPromptSubmit hook 讀出全部記憶附進那一輪。
和提醒共用 `jarvis.db`。hook 由 Claude Code 直接用檔案路徑執行，這個模組只能用標準函式庫。
"""

import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

# 兩個 process 同時寫入時，等對方釋放鎖的秒數
_BUSY_TIMEOUT = 5
# 一條記憶的長度上限；記憶是一句話的事實或偏好，不是整段文件
MAX_CHARS = 200

_SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    created REAL NOT NULL
)
"""


@dataclass(frozen=True)
class Memory:
    id: int
    text: str
    # Unix 時間（秒）
    created: float

    @property
    def created_date(self) -> str:
        return datetime.fromtimestamp(self.created).astimezone().strftime("%Y-%m-%d")


class MemoryStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=_BUSY_TIMEOUT, isolation_level=None)
        # 刪除時把內容覆寫成 0，「忘記」後資料庫檔案裡也找不到原文
        conn.execute("PRAGMA secure_delete = ON")
        conn.execute(_SCHEMA)
        return conn

    def add(self, text: str) -> Memory:
        text = " ".join(text.split())
        if not text:
            raise ValueError("記憶內容不能是空的")
        if len(text) > MAX_CHARS:
            raise ValueError(f"一條記憶最多 {MAX_CHARS} 字，請拆成幾條較短的事實")
        now = time.time()
        with closing(self._connect()) as conn:
            cur = conn.execute("INSERT INTO memories (text, created) VALUES (?, ?)", (text, now))
            assert cur.lastrowid is not None
            return Memory(cur.lastrowid, text, now)

    def all(self) -> list[Memory]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT id, text, created FROM memories ORDER BY id").fetchall()
        return [Memory(*row) for row in rows]

    def delete(self, memory_ids: list[int]) -> list[Memory]:
        """真的刪掉（不留紀錄），回傳實際刪掉的記憶；找不到的編號略過。"""
        if not memory_ids:
            return []
        marks = ",".join("?" * len(memory_ids))
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                f"SELECT id, text, created FROM memories WHERE id IN ({marks}) ORDER BY id",
                memory_ids,
            ).fetchall()
            conn.execute(f"DELETE FROM memories WHERE id IN ({marks})", memory_ids)
            conn.execute("COMMIT")
        return [Memory(*row) for row in rows]
