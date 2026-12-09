"""過去對話的紀錄與搜尋（決定紀錄 033）。

主程式每輪結束時存「使用者的話、最後的回答、用了哪些工具」，不存工具回傳的原文（信件、網頁）。
MCP server 的 search_conversations 搜尋、delete_conversations 刪除。和記憶、提醒共用 `jarvis.db`。
中文不好斷詞，FTS5 預設切不開、trigram 又搜不到兩個字的詞，先用 LIKE 全表比對；個人用量一年
頂多幾千輪，慢了再加索引。
"""

import json
import sqlite3
import time
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

_BUSY_TIMEOUT = 5
# 一次搜尋最多回傳幾輪；回答只留關鍵字附近一段，避免把整段舊回答塞回對話
MAX_RESULTS = 20
SNIPPET_CHARS = 300

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created REAL NOT NULL,
    source TEXT NOT NULL,
    user_text TEXT NOT NULL,
    answer TEXT NOT NULL,
    tools TEXT NOT NULL
)
"""


@dataclass(frozen=True)
class Turn:
    id: int
    # Unix 時間（秒）
    created: float
    source: str
    user_text: str
    answer: str
    tools: tuple[str, ...]

    @property
    def created_local(self) -> str:
        return datetime.fromtimestamp(self.created).astimezone().strftime("%Y-%m-%d %H:%M")


def _turn(row: tuple[int, float, str, str, str, str]) -> Turn:
    tid, created, source, user_text, answer, tools = row
    return Turn(tid, created, source, user_text, answer, tuple(json.loads(tools)))


def _escape_like(word: str) -> str:
    return word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _day_range(day: str) -> tuple[float, float]:
    """本機時間某一天的起訖（Unix 秒）；格式不對丟 ValueError。"""
    start = datetime.combine(date.fromisoformat(day), datetime.min.time()).astimezone()
    return start.timestamp(), (start + timedelta(days=1)).timestamp()


def snippet(text: str, words: list[str], limit: int = SNIPPET_CHARS) -> str:
    """取第一個關鍵字附近的一段；沒找到就取開頭。"""
    if len(text) <= limit:
        return text
    hits = [i for i in (text.lower().find(w.lower()) for w in words) if i >= 0]
    start = max(0, min(hits) - limit // 3) if hits else 0
    end = start + limit
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


class ConversationStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=_BUSY_TIMEOUT, isolation_level=None)
        # 刪除時把內容覆寫成 0，刪掉的對話在資料庫檔案裡也找不到原文
        conn.execute("PRAGMA secure_delete = ON")
        conn.execute(_SCHEMA)
        return conn

    def add(
        self,
        user_text: str,
        answer: str,
        tools: list[str],
        source: str,
        keep_days: float,
        now: float | None = None,
    ) -> Turn:
        """存一輪，並刪掉超過保留天數的舊紀錄（每輪順便清，不另外排程）。"""
        now = time.time() if now is None else now
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "INSERT INTO conversations (created, source, user_text, answer, tools)"
                " VALUES (?, ?, ?, ?, ?)",
                (now, source, user_text, answer, json.dumps(tools, ensure_ascii=False)),
            )
            conn.execute("DELETE FROM conversations WHERE created < ?", (now - keep_days * 86400,))
            conn.execute("COMMIT")
            assert cur.lastrowid is not None
            return Turn(cur.lastrowid, now, source, user_text, answer, tuple(tools))

    def search(
        self,
        query: str = "",
        days: float | None = None,
        on_date: str = "",
        limit: int = MAX_RESULTS,
        now: float | None = None,
    ) -> list[Turn]:
        """用空白分開的關鍵字都要出現（使用者的話或回答都算），新的在前。

        days 只找最近幾天；on_date（YYYY-MM-DD）只找那一天。三個條件都沒給時丟 ValueError，
        避免一次把全部紀錄倒回對話。
        """
        words = query.split()
        if not words and days is None and not on_date:
            raise ValueError("要給關鍵字、最近幾天或日期其中一個")
        where: list[str] = []
        params: list[object] = []
        for word in words:
            pattern = f"%{_escape_like(word)}%"
            where.append("(user_text LIKE ? ESCAPE '\\' OR answer LIKE ? ESCAPE '\\')")
            params += [pattern, pattern]
        if days is not None:
            now = time.time() if now is None else now
            where.append("created >= ?")
            params.append(now - days * 86400)
        if on_date:
            start, end = _day_range(on_date)
            where.append("created >= ? AND created < ?")
            params += [start, end]
        sql = (
            "SELECT id, created, source, user_text, answer, tools FROM conversations"
            f" WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?"
        )
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, [*params, max(1, min(limit, MAX_RESULTS))]).fetchall()
        return [_turn(row) for row in rows]

    def delete(self, turn_ids: Sequence[int] = (), on_date: str = "") -> list[Turn]:
        """真的刪掉指定的幾輪或某一天的全部，回傳實際刪掉的；找不到的略過。"""
        if not turn_ids and not on_date:
            return []
        where: list[str] = []
        params: list[object] = []
        if turn_ids:
            where.append(f"id IN ({','.join('?' * len(turn_ids))})")
            params += list(turn_ids)
        if on_date:
            start, end = _day_range(on_date)
            where.append("(created >= ? AND created < ?)")
            params += [start, end]
        cond = " OR ".join(where)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT id, created, source, user_text, answer, tools FROM conversations"
                f" WHERE {cond} ORDER BY id",
                params,
            ).fetchall()
            conn.execute(f"DELETE FROM conversations WHERE {cond}", params)
            conn.execute("COMMIT")
        return [_turn(row) for row in rows]
