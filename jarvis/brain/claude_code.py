"""常駐 Claude Code 的大腦實作（決定紀錄 003）。

只啟動一次 `claude -p`，之後用 stream-json 持續送入使用者訊息，不必每輪重新啟動。
"""

import asyncio
import json
import shutil
from collections import deque
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

from jarvis.brain.base import Brain, BrainError, BrainEvent, TextDelta, ToolUse, TurnDone

# 工具結果可能很長，單行 JSON 超過 asyncio 預設的 64KB 上限
_LINE_LIMIT = 16 * 1024 * 1024
_CLOSE_TIMEOUT = 10

STREAM_ARGS = [
    "-p",
    "--input-format",
    "stream-json",
    "--output-format",
    "stream-json",
    "--verbose",
    "--include-partial-messages",
]


def default_command() -> list[str]:
    exe = shutil.which("claude")
    if exe is None:
        raise BrainError("找不到 claude 指令，請先安裝 Claude Code 並確認在 PATH 上")
    return [exe, *STREAM_ARGS]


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
            ToolUse(b.get("name", ""), b.get("input") or {})
            for b in blocks
            if b.get("type") == "tool_use"
        ]
    if kind == "result":
        return [
            TurnDone(
                result=event.get("result") or "",
                is_error=bool(event.get("is_error")) or event.get("subtype") != "success",
                duration_ms=event.get("duration_ms"),
            )
        ]
    return []


class ClaudeCodeBrain(Brain):
    def __init__(self, command: Sequence[str] | None = None, cwd: Path | None = None) -> None:
        self._command = list(command) if command is not None else None
        self._cwd = cwd
        self._proc: asyncio.subprocess.Process | None = None
        self._stderr_tail: deque[str] = deque(maxlen=20)
        self._stderr_task: asyncio.Task[None] | None = None
        # 同一時間只能有一輪在跑，否則兩輪的輸出會交錯
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        if self._proc is not None:
            return
        command = self._command if self._command is not None else default_command()
        self._proc = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=self._cwd,
            limit=_LINE_LIMIT,
        )
        # stderr 一定要持續讀掉，否則緩衝區滿了 process 會卡住
        self._stderr_task = asyncio.create_task(self._drain_stderr())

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

    async def ask(self, text: str) -> AsyncIterator[BrainEvent]:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.stdout is None:
            raise BrainError("大腦尚未啟動，請先呼叫 start()")
        async with self._lock:
            message = {"type": "user", "message": {"role": "user", "content": text}}
            try:
                proc.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
                await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError) as err:
                raise await self._died(proc) from err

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
                for item in parse_event(event):
                    yield item
                    if isinstance(item, TurnDone):
                        return

    async def close(self) -> None:
        proc, self._proc = self._proc, None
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
