"""常駐 Claude Code 的大腦實作（決定紀錄 003）。

只啟動一次 `claude -p`，之後用 stream-json 持續送入使用者訊息，不必每輪重新啟動。

需要確認的動作與 AskUserQuestion 會以 `control_request`（subtype `can_use_tool`）送來，
由 JARVIS 轉問使用者後回 `control_response`。這個格式取自官方 Python Agent SDK 的原始碼
（文件未寫明），尚未用真的 Claude Code 驗證。
"""

import asyncio
import json
import os
import shutil
import sys
from collections import deque
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

from jarvis.brain.base import (
    AskPermission,
    Brain,
    BrainError,
    BrainEvent,
    PermissionDecision,
    PermissionRequest,
    TextDelta,
    ToolResult,
    ToolUse,
    TurnDone,
)
from jarvis.config import get_settings
from jarvis.log import log_event
from jarvis.memory.context import MemoryContext, with_memory
from jarvis.safety import action_guard, delete_guard, secret_guard
from jarvis.tools.server import SERVER_NAME

# 工具結果可能很長，單行 JSON 超過 asyncio 預設的 64KB 上限
_LINE_LIMIT = 16 * 1024 * 1024
_CLOSE_TIMEOUT = 10

SETTINGS_FILE = Path(__file__).with_name("claude_settings.json")
DELETE_GUARD_FILE = Path(delete_guard.__file__).resolve()
ACTION_GUARD_FILE = Path(action_guard.__file__).resolve()
SECRET_GUARD_FILE = Path(secret_guard.__file__).resolve()
# Claude Code 的工作資料夾是家目錄，人設要用絕對路徑（決定紀錄 008）
PERSONA_FILE = Path(__file__).resolve().parents[2] / "prompts" / "persona.md"

STREAM_ARGS = [
    "-p",
    "--input-format",
    "stream-json",
    "--output-format",
    "stream-json",
    "--verbose",
    "--include-partial-messages",
    # 沒有這個參數時，需要確認的動作會直接被拒絕（錯誤訊息還會誤導成「不在允許的資料夾」），
    # 不會以 can_use_tool 送來給 JARVIS 詢問使用者
    "--permission-prompt-tool",
    "stdio",
    # 工作資料夾是家目錄時，~/.claude 會被當成「專案層級」設定，使用者自己的
    # ~/.claude/CLAUDE.md 也會載入；不讀 project 層級才能擋掉
    "--setting-sources",
    "user,local",
    "--disallowedTools",
    "Agent",
]

# 關掉內建子代理（general-purpose、Explore 等），只在 -p 模式有效
# 關掉 Claude Code 內建的 auto memory，長期記憶只存在 JARVIS 自己的資料庫（決定紀錄 021）
ISOLATION_ENV = {
    "CLAUDE_AGENT_SDK_DISABLE_BUILTIN_AGENTS": "1",
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
}

# MCP 工具預設延後載入，模型要先 ToolSearch 才能呼叫，實測時都改用 shell 查時間；
# 關掉後 JARVIS 的工具會一開始就完整載入，模型會自己選用（決定紀錄 006）
TOOL_SEARCH_ENV = {"ENABLE_TOOL_SEARCH": "false"}

# init 事件中要記進日誌的元件清單
_INIT_FIELDS = ("mcp_servers", "plugins", "skills", "agents", "tools")


def mcp_config() -> dict[str, Any]:
    """JARVIS 自訂工具的 MCP 設定（決定紀錄 006）。"""
    # Claude Code 的工作資料夾是家目錄，專案又沒有打包安裝，要靠 PYTHONPATH 才找得到 jarvis
    repo_root = Path(__file__).resolve().parents[2]
    # MCP server 的工作資料夾是家目錄、讀不到 repo 的 .env，資料夾要用絕對路徑傳給它，
    # 提醒才會和主程式寫在同一個資料庫（決定紀錄 010）
    settings = get_settings()
    data_dir = settings.data_dir.resolve()
    env = {
        "PYTHONPATH": str(repo_root),
        "PYTHONUTF8": "1",
        "JARVIS_DATA_DIR": str(data_dir),
    }
    # save_skill 要寫進 Claude Code 讀 skill 的資料夾（決定紀錄 031）
    if settings.claude_config_dir is not None:
        env["JARVIS_CLAUDE_CONFIG_DIR"] = str(settings.claude_config_dir.resolve())
    return {
        "mcpServers": {
            SERVER_NAME: {
                "type": "stdio",
                "command": sys.executable,
                "args": ["-m", "jarvis.tools.server"],
                "env": env,
            }
        }
    }


def claude_settings() -> dict[str, Any]:
    """傳給 Claude Code 的設定：隔離元件的固定設定，加上刪除、動作把關與擋讀 .env 的 hook。"""
    # 隔離帳號同步的元件（決定紀錄 003 實驗結果）：CLAUDE_CONFIG_DIR 只換掉設定資料夾，
    # claude.ai 連接器、外掛、skills 仍會載入，要靠這份設定關掉
    settings: dict[str, Any] = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    # 刪除、覆蓋前一定詢問（決定紀錄 007）；hook 的 Python 路徑每台電腦不同，啟動時才組出來
    delete_hook = {"type": "command", "command": f'"{sys.executable}" "{DELETE_GUARD_FILE}"'}
    # 關機、結束程式、安裝套件、推送這類動作前一定詢問（決定紀錄 017）
    action_hook = {"type": "command", "command": f'"{sys.executable}" "{ACTION_GUARD_FILE}"'}
    # 擋模型讀 .env（決定紀錄 016）；和刪除把關同時有意見時，Claude Code 以 deny 優先
    secret_hook = {"type": "command", "command": f'"{sys.executable}" "{SECRET_GUARD_FILE}"'}
    settings["hooks"] = {
        "PreToolUse": [
            {"matcher": "|".join(delete_guard.GUARDED_TOOLS), "hooks": [delete_hook]},
            {"matcher": "|".join(secret_guard.GUARDED_TOOLS), "hooks": [secret_hook]},
            {"matcher": "|".join(action_guard.GUARDED_TOOLS), "hooks": [action_hook]},
        ],
    }
    # confirm 等級的 JARVIS 工具一律先問使用者，不靠模型自己記得問
    confirm_tools = ("forget", "save_skill", "delete_skill", "delete_conversations")
    settings["permissions"] = {"ask": [f"mcp__{SERVER_NAME}__{name}" for name in confirm_tools]}
    return settings


def default_command(permission_mode: str | None = None) -> list[str]:
    exe = shutil.which("claude")
    if exe is None:
        raise BrainError("找不到 claude 指令，請先安裝 Claude Code 並確認在 PATH 上")
    # --strict-mcp-config：只載入 JARVIS 自己的 MCP，不讀使用者或帳號設定的其他 MCP
    mcp = ["--mcp-config", json.dumps(mcp_config()), "--strict-mcp-config"]
    mode = ["--permission-mode", permission_mode] if permission_mode else []
    settings = ["--settings", json.dumps(claude_settings())]
    # 找不到人設就不啟動，避免在沒有人設的情況下默默跑起來
    if not PERSONA_FILE.is_file():
        raise BrainError(f"找不到人設檔：{PERSONA_FILE}")
    # 接在 Claude Code 預設 system prompt 後面，保留它的工具使用說明（決定紀錄 008）
    persona = ["--append-system-prompt-file", str(PERSONA_FILE)]
    # 內建工具白名單：用不到的工具每輪都會送出完整說明（決定紀錄 028）
    tools = ["--tools", get_settings().claude_tools]
    return [exe, *STREAM_ARGS, *settings, *persona, *tools, *mcp, *mode]


def parse_event(event: dict[str, Any]) -> list[BrainEvent]:
    """把一行 stream-json 轉成大腦事件；與 JARVIS 無關的事件（狀態、限流等）回傳空清單。"""
    kind = event.get("type")
    if kind == "stream_event":
        inner = event.get("event", {})
        delta = inner.get("delta", {})
        if inner.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
            return [TextDelta(delta.get("text", ""))]
        return []
    if kind == "assistant":
        blocks = event.get("message", {}).get("content", [])
        return [
            ToolUse(b.get("name", ""), b.get("input") or {}, b.get("id", ""))
            for b in blocks
            if b.get("type") == "tool_use"
        ]
    if kind == "user":
        # 工具結果以 user 訊息送回；使用者自己的話不會出現在輸出裡
        blocks = event.get("message", {}).get("content", [])
        if not isinstance(blocks, list):
            return []
        return [
            ToolResult(b.get("tool_use_id", ""), bool(b.get("is_error")), _result_text(b))
            for b in blocks
            if isinstance(b, dict) and b.get("type") == "tool_result"
        ]
    if kind == "result":
        # hook 直接擋下（deny）與使用者拒絕都會列在 permission_denials
        denials = event.get("permission_denials") or []
        return [
            TurnDone(
                result=event.get("result") or "",
                is_error=bool(event.get("is_error")) or event.get("subtype") != "success",
                duration_ms=event.get("duration_ms"),
                denied_ids=tuple(d.get("tool_use_id", "") for d in denials),
            )
        ]
    return []


def _result_text(block: dict[str, Any]) -> str:
    """tool_result 的內容可能是字串，也可能是 [{type: text, text: ...}] 清單。"""
    content = block.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"
        )
    return ""


def init_summary(event: dict[str, Any]) -> dict[str, Any]:
    """從 init 事件取出載入的元件名稱，用來確認隔離有沒有生效。"""
    summary: dict[str, Any] = {
        "claude_code_version": event.get("claude_code_version"),
        # 確認 auto mode 真的生效（決定紀錄 003）
        "permission_mode": event.get("permissionMode"),
    }
    for key in _INIT_FIELDS:
        items = event.get(key) or []
        # mcp_servers、plugins 是物件，其餘是字串
        summary[key] = [i.get("name", "") if isinstance(i, dict) else i for i in items]
    return summary


def _hook_reason(request: dict[str, Any]) -> str | None:
    """hook 要求詢問時的原因；其他來源（權限規則、auto mode 分類器）的原因不顯示。"""
    if request.get("decision_reason_type") != "hook":
        return None
    reason = request.get("decision_reason")
    return reason if isinstance(reason, str) and reason else None


def permission_response(
    request_id: str, decision: PermissionDecision, original_input: dict[str, Any]
) -> dict[str, Any]:
    """組出回給 Claude Code 的 control_response。"""
    if decision.allow:
        # allow 一定要帶 updatedInput，沒改寫就原樣送回
        updated = decision.updated_input if decision.updated_input is not None else original_input
        body: dict[str, Any] = {"behavior": "allow", "updatedInput": updated}
    else:
        body = {"behavior": "deny", "message": decision.message or "使用者拒絕了這個動作"}
    return {
        "type": "control_response",
        "response": {"subtype": "success", "request_id": request_id, "response": body},
    }


class ClaudeCodeBrain(Brain):
    def __init__(
        self,
        command: Sequence[str] | None = None,
        cwd: Path | None = None,
        ask_permission: AskPermission | None = None,
        permission_mode: str | None = None,
        config_dir: Path | None = None,
        memory_context: MemoryContext | None = None,
    ) -> None:
        self._command = list(command) if command is not None else None
        # 附在使用者的話前面的長期記憶（決定紀錄 021）；None 代表不帶記憶
        self._memory_context = memory_context
        # 這段對話最後附上的記憶；一樣就不再附，避免對話紀錄裡疊好幾份
        self._sent_memory: str | None = None
        self._cwd = cwd
        self._config_dir = config_dir
        # 沒有提供時，所有需要確認的動作一律拒絕
        self._ask_permission = ask_permission
        self._permission_mode = permission_mode
        self._proc: asyncio.subprocess.Process | None = None
        self._stderr_tail: deque[str] = deque(maxlen=20)
        self._stderr_task: asyncio.Task[None] | None = None
        # 同一時間只能有一輪在跑，否則兩輪的輸出會交錯
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        if self._proc is not None:
            return
        self._sent_memory = None
        command = (
            self._command if self._command is not None else default_command(self._permission_mode)
        )
        env = {**os.environ, **ISOLATION_ENV, **TOOL_SEARCH_ENV}
        if self._config_dir is not None:
            # 資料夾不存在代表還沒在這個設定資料夾登入過，直接啟動會卡在未登入的錯誤
            if not self._config_dir.is_dir():
                raise BrainError(
                    f"Claude Code 設定資料夾不存在：{self._config_dir}，"
                    "請先設定 CLAUDE_CONFIG_DIR 指向它並執行 claude 登入"
                )
            env["CLAUDE_CONFIG_DIR"] = str(self._config_dir)
        self._proc = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=self._cwd,
            env=env,
            limit=_LINE_LIMIT,
        )
        # stderr 一定要持續讀掉，否則緩衝區滿了 process 會卡住
        self._stderr_task = asyncio.create_task(self._drain_stderr())
        # 比照官方 SDK，先送 initialize 宣告自己是 host；它的回覆在讀輸出時略過
        await self._write(
            self._proc,
            {
                "type": "control_request",
                "request_id": f"req_init_{os.urandom(4).hex()}",
                "request": {"subtype": "initialize", "hooks": None},
            },
        )

    async def _drain_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        async for raw in self._proc.stderr:
            self._stderr_tail.append(raw.decode("utf-8", errors="replace").rstrip())

    async def _died(self, proc: asyncio.subprocess.Process) -> BrainError:
        await proc.wait()
        # 先把 stderr 讀完，錯誤訊息才會完整
        if self._stderr_task is not None:
            await self._stderr_task
        code = proc.returncode
        tail = "\n".join(self._stderr_tail) or "（沒有錯誤輸出）"
        return BrainError(f"Claude Code 意外結束（exit code {code}）：\n{tail}")

    async def _write(self, proc: asyncio.subprocess.Process, message: dict[str, Any]) -> None:
        assert proc.stdin is not None
        try:
            proc.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
            await proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as err:
            raise await self._died(proc) from err

    async def _handle_control(
        self, proc: asyncio.subprocess.Process, event: dict[str, Any]
    ) -> None:
        request_id = event.get("request_id", "")
        request = event.get("request", {})
        if request.get("subtype") != "can_use_tool":
            error = f"JARVIS 不支援 {request.get('subtype')}"
            await self._write(
                proc,
                {
                    "type": "control_response",
                    "response": {"subtype": "error", "request_id": request_id, "error": error},
                },
            )
            return
        tool_input = request.get("input") or {}
        if self._ask_permission is None:
            decision = PermissionDecision(allow=False, message="目前沒有人可以確認，已拒絕")
        else:
            decision = await self._ask_permission(
                PermissionRequest(
                    tool_name=request.get("tool_name", ""),
                    input=tool_input,
                    title=request.get("title"),
                    description=request.get("description"),
                    reason=_hook_reason(request),
                )
            )
        await self._write(proc, permission_response(request_id, decision, tool_input))

    async def ask(self, text: str) -> AsyncIterator[BrainEvent]:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.stdout is None:
            raise BrainError("大腦尚未啟動，請先呼叫 start()")
        # /clear 這類指令原樣送出；其他的話只在對話第一句或記憶變動時附上長期記憶
        if self._memory_context is not None and not text.startswith("/"):
            context = self._memory_context()
            if context != self._sent_memory:
                text = with_memory(context, text, updated=self._sent_memory is not None)
                self._sent_memory = context
        async with self._lock:
            await self._write(proc, {"type": "user", "message": {"role": "user", "content": text}})

            while True:
                raw = await proc.stdout.readline()
                if not raw:
                    raise await self._died(proc)
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError as err:
                    raise BrainError(f"Claude Code 輸出不是 JSON：{line[:200]}") from err
                if event.get("type") == "control_request":
                    await self._handle_control(proc, event)
                    continue
                if event.get("type") == "system" and event.get("subtype") == "init":
                    log_event("claude_init", **init_summary(event))
                    continue
                for item in parse_event(event):
                    yield item
                    if isinstance(item, TurnDone):
                        return

    async def reset(self) -> None:
        # 不重啟 process，送 /clear 即可換新 session（決定紀錄 003「清空對話」實驗）
        async for event in self.ask("/clear"):
            if isinstance(event, TurnDone) and event.is_error:
                raise BrainError(f"清空對話失敗：{event.result or '（沒有錯誤訊息）'}")
        # 新 session 看不到先前附的記憶，下一句要重新附
        self._sent_memory = None

    async def close(self) -> None:
        proc, self._proc = self._proc, None
        self._sent_memory = None
        if proc is None:
            return
        if proc.stdin is not None:
            proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), _CLOSE_TIMEOUT)
        except TimeoutError:
            proc.kill()
            await proc.wait()
        if self._stderr_task is not None:
            await self._stderr_task
            self._stderr_task = None
