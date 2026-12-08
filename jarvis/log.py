"""結構化 JSON 日誌：每行一筆 JSON，寫到日誌資料夾的 jarvis.jsonl。"""

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from jarvis.brain.base import (
    BrainEvent,
    PermissionDecision,
    PermissionRequest,
    TextDelta,
    ToolResult,
    ToolUse,
    TurnDone,
)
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


# 工具輸入與錯誤訊息只記開頭，避免整份檔案內容或長篇錯誤塞進日誌（決定紀錄 029）
_DETAIL_LIMIT = 200
# Bash、PowerShell 的 description 是模型自己寫的說明，和 command 重複
_SKIP_INPUT_KEYS = {"description"}


def _seconds(value: float | None) -> float | None:
    return round(value, 3) if value is not None else None


def _clip(text: str) -> str:
    return text if len(text) <= _DETAIL_LIMIT else text[: _DETAIL_LIMIT - 3] + "..."


def _input_summary(data: dict[str, Any]) -> str:
    kept = {k: v for k, v in data.items() if k not in _SKIP_INPUT_KEYS}
    return _clip(json.dumps(kept, ensure_ascii=False))


@dataclass
class TurnRecord:
    """記錄一輪對話各階段的耗時。秒數都從使用者送出開始算。"""

    text: str
    start: float = field(default_factory=time.perf_counter)
    first_event_s: float | None = None
    # 模型首字：第一段文字出現的時間（之後接語音時，這是開始念的時間點）
    first_text_s: float | None = None
    tools: list[str] = field(default_factory=list)
    # 每個工具呼叫的輸入摘要與結果：status 是 ok／error／denied，沒收到結果就沒有 status
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    _calls_by_id: dict[str, dict[str, Any]] = field(default_factory=dict, init=False, repr=False)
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
            call: dict[str, Any] = {"name": event.name, "input": _input_summary(event.input)}
            self.tool_calls.append(call)
            if event.id:
                self._calls_by_id[event.id] = call
        elif isinstance(event, ToolResult):
            done = self._calls_by_id.get(event.tool_use_id)
            if done is not None:
                done["status"] = "error" if event.is_error else "ok"
                # 成功的結果可能是信件、網頁內容，不記；失敗只記錯誤訊息開頭
                if event.is_error:
                    done["error"] = _clip(event.content)
        elif isinstance(event, TurnDone):
            # 被擋下的動作也會先收到 is_error 的結果，這裡改標成 denied，保留拒絕原因
            for tool_use_id in event.denied_ids:
                denied = self._calls_by_id.get(tool_use_id)
                if denied is not None:
                    denied["status"] = "denied"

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
            "tool_calls": self.tool_calls,
            "permissions": self.permissions,
            "is_error": is_error,
            "claude_duration_ms": claude_ms,
            # 中文提問的回答混進英文句子（決定紀錄 018），先記錄頻率，語音階段再攔截
            "english": not is_error and mixed_english(self.text, answer),
        }
