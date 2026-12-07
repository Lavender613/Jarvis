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


@dataclass(frozen=True)
class TurnDone:
    """這一輪結束。"""

    result: str
    is_error: bool = False
    duration_ms: int | None = None


BrainEvent = TextDelta | ToolUse | TurnDone


@dataclass(frozen=True)
class PermissionRequest:
    """大腦要執行需要確認的動作，或要問使用者問題（AskUserQuestion）。"""

    tool_name: str
    input: dict[str, Any] = field(default_factory=dict)
    title: str | None = None
    description: str | None = None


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
