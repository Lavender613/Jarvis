"""大腦介面：呼叫端只依賴這裡的型別，換實作（Claude Code、Claude API）不改呼叫端。"""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class TextDelta:
    """回答的一段文字（逐字串流）。"""

    text: str


@dataclass(frozen=True)
class ToolUse:
    """大腦開始使用某個工具。"""

    name: str
    input: dict[str, Any] = field(default_factory=dict)
    # 用來對應 ToolResult 與被拒絕的動作；沒有就是空字串
    id: str = ""


@dataclass(frozen=True)
class ToolResult:
    """工具執行完的結果。被 hook 或使用者拒絕的動作也會收到，is_error 為 True。"""

    tool_use_id: str
    is_error: bool = False
    content: str = ""


@dataclass(frozen=True)
class TurnDone:
    """這一輪結束。"""

    result: str
    is_error: bool = False
    duration_ms: int | None = None
    # 這一輪被 hook 擋下或使用者拒絕的工具呼叫 id
    denied_ids: tuple[str, ...] = ()


BrainEvent = TextDelta | ToolUse | ToolResult | TurnDone


@dataclass(frozen=True)
class PermissionRequest:
    """大腦要執行需要確認的動作，或要問使用者問題（AskUserQuestion）。"""

    tool_name: str
    input: dict[str, Any] = field(default_factory=dict)
    title: str | None = None
    description: str | None = None
    # JARVIS 的 hook 要求詢問時給的原因（決定紀錄 030），例如「會覆寫既有檔案 xxx」
    reason: str | None = None


@dataclass(frozen=True)
class PermissionDecision:
    """使用者的回覆。updated_input 用來改寫工具參數，例如帶回 AskUserQuestion 的答案。"""

    allow: bool
    message: str = ""
    updated_input: dict[str, Any] | None = None


AskPermission = Callable[[PermissionRequest], Awaitable[PermissionDecision]]


class BrainError(RuntimeError):
    """大腦無法啟動或中途失效。"""


class Brain(ABC):
    @abstractmethod
    async def start(self) -> None:
        """啟動大腦（常駐型實作在這裡建立 process）。"""

    @abstractmethod
    def ask(self, text: str) -> AsyncIterator[BrainEvent]:
        """送出一句話，依序產生事件，最後一個一定是 TurnDone。"""

    @abstractmethod
    async def reset(self) -> None:
        """清空對話上下文，下一輪從新的 session 開始。"""

    @abstractmethod
    async def close(self) -> None:
        """關閉大腦並釋放資源。"""
