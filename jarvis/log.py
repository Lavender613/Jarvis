"""結構化 JSON 日誌：每行一筆 JSON，寫到日誌資料夾的 jarvis.jsonl。"""

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from jarvis.brain.base import BrainEvent, PermissionDecision, PermissionRequest, TextDelta, ToolUse
from jarvis.brain.language import mixed_english

LOG_FILE = "jarvis.jsonl"

logger = logging.getLogger("jarvis")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created)
            .astimezone()
            .isoformat("T", "milliseconds"),
            "level": record.levelname,
            "event": record.getMessage(),
        }
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            data.update(fields)
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return json.dumps(data, ensure_ascii=False)


def setup_logging(log_dir: Path) -> Path:
    """設定 jarvis logger 寫 JSON 到檔案，回傳日誌檔路徑。"""
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / LOG_FILE
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(JsonFormatter())
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    # 不往 root logger 傳，避免印到終端機打斷對話
    logger.propagate = False
    return path


def log_event(event: str, **fields: Any) -> None:
    logger.info(event, extra={"fields": fields})


def _seconds(value: float | None) -> float | None:
    return round(value, 3) if value is not None else None


@dataclass
class TurnRecord:
    """記錄一輪對話各階段的耗時。秒數都從使用者送出開始算。"""

    text: str
    start: float = field(default_factory=time.perf_counter)
    first_event_s: float | None = None
    # 模型首字：第一段文字出現的時間（之後接語音時，這是開始念的時間點）
    first_text_s: float | None = None
    tools: list[str] = field(default_factory=list)
    permissions: list[dict[str, Any]] = field(default_factory=list)
    # 等使用者回答權限確認的時間，計算模型實際耗時時要扣掉
    permission_wait_s: float = 0.0

    def elapsed(self) -> float:
        return time.perf_counter() - self.start

    def on_event(self, event: BrainEvent) -> None:
        now = self.elapsed()
        if self.first_event_s is None:
            self.first_event_s = now
        if isinstance(event, TextDelta) and self.first_text_s is None and event.text:
            self.first_text_s = now
        elif isinstance(event, ToolUse):
            self.tools.append(event.name)

    def on_permission(
        self, request: PermissionRequest, decision: PermissionDecision, waited: float
    ) -> None:
        self.permission_wait_s += waited
        self.permissions.append(
            {"tool": request.tool_name, "allow": decision.allow, "wait_s": _seconds(waited)}
        )

    def fields(self, *, is_error: bool, claude_ms: int | None, answer: str = "") -> dict[str, Any]:
        return {
            "text": self.text,
            "first_event_s": _seconds(self.first_event_s),
            "first_text_s": _seconds(self.first_text_s),
            "total_s": _seconds(self.elapsed()),
            "permission_wait_s": _seconds(self.permission_wait_s),
            "tools": self.tools,
            "permissions": self.permissions,
            "is_error": is_error,
            "claude_duration_ms": claude_ms,
            # 中文提問的回答混進英文句子（決定紀錄 018），先記錄頻率，語音階段再攔截
            "english": not is_error and mixed_english(self.text, answer),
        }
