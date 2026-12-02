import asyncio
import sys
import textwrap
from pathlib import Path

import pytest

from jarvis.brain.base import BrainError, TextDelta, ToolUse, TurnDone
from jarvis.brain.claude_code import ClaudeCodeBrain, parse_event

# 假的 claude：每收到一行使用者訊息，就照 stream-json 格式回一個工具呼叫、兩段文字和 result
FAKE_CLAUDE = textwrap.dedent(
    """
    import json, sys

    def out(ev):
        print(json.dumps(ev, ensure_ascii=False), flush=True)

    out({"type": "system", "subtype": "init"})
    for n, line in enumerate(sys.stdin, 1):
        text = json.loads(line)["message"]["content"]
        if text == "崩潰":
            print("模擬錯誤", file=sys.stderr, flush=True)
            sys.exit(3)
        out({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Glob", "input": {"pattern": "*.py"}}]}})
        for part in ("收到：", text):
            out({"type": "stream_event", "event": {"type": "content_block_delta",
                 "delta": {"type": "text_delta", "text": part}}})
        out({"type": "rate_limit_event"})
        out({"type": "result", "subtype": "success", "is_error": False,
             "result": f"第{n}輪", "duration_ms": 5})
    """
)


@pytest.fixture
def fake_cli(tmp_path: Path) -> list[str]:
    script = tmp_path / "fake_claude.py"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    return [sys.executable, str(script)]


async def _collect(brain: ClaudeCodeBrain, text: str) -> list[object]:
    return [event async for event in brain.ask(text)]


async def _run_turns(brain: ClaudeCodeBrain, *texts: str) -> list[list[object]]:
    await brain.start()
    try:
        return [await _collect(brain, t) for t in texts]
    finally:
        await brain.close()


def test_parse_event_ignores_unrelated() -> None:
    assert parse_event({"type": "system", "subtype": "init"}) == []
    assert parse_event({"type": "stream_event", "event": {"type": "message_start"}}) == []
    assert parse_event({"type": "assistant", "message": {"content": [{"type": "text"}]}}) == []


def test_parse_event_error_result() -> None:
    events = parse_event({"type": "result", "subtype": "error_max_turns", "is_error": False})
    assert events == [TurnDone(result="", is_error=True, duration_ms=None)]


def test_multiple_turns_on_one_process(fake_cli: list[str]) -> None:
    first, second = asyncio.run(_run_turns(ClaudeCodeBrain(command=fake_cli), "你好", "再一次"))

    assert first == [
        ToolUse("Glob", {"pattern": "*.py"}),
        TextDelta("收到："),
        TextDelta("你好"),
        TurnDone(result="第1輪", is_error=False, duration_ms=5),
    ]
    # 同一個 process 接著回答，輪數往上加
    assert second[-1] == TurnDone(result="第2輪", is_error=False, duration_ms=5)


def test_process_crash_raises_with_stderr(fake_cli: list[str]) -> None:
    with pytest.raises(BrainError, match="模擬錯誤"):
        asyncio.run(_run_turns(ClaudeCodeBrain(command=fake_cli), "崩潰"))


def test_ask_before_start_raises() -> None:
    brain = ClaudeCodeBrain(command=["unused"])
    with pytest.raises(BrainError, match="尚未啟動"):
        asyncio.run(_collect(brain, "你好"))
