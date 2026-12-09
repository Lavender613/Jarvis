"""桌面外殼的背景模式（決定紀錄 025、026）：JSON 輸出、排程鎖、結束指令、對話與權限確認。"""

import asyncio
import io
import json
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from jarvis.__main__ import DesktopChat, memory_notice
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
from jarvis.scheduler.lock import SchedulerLock
from jarvis.ui.display import JsonDisplay, TerminalDisplay


def test_json_display_writes_one_ascii_line_per_event() -> None:
    stream = io.StringIO()
    display = JsonDisplay(stream)
    display.notice("提醒 09:00", "開會\n帶筆電")
    display.warn("通知失敗")
    lines = stream.getvalue().splitlines()
    assert len(lines) == 2
    assert all(line.isascii() for line in lines)
    first, second = (json.loads(line) for line in lines)
    assert first["type"] == "notice"
    assert first["title"] == "提醒 09:00" and first["body"] == "開會\n帶筆電"
    assert "ts" in first
    assert second == {"type": "warning", "ts": second["ts"], "text": "通知失敗"}


def test_terminal_display_indents_multiline_body(capsys: pytest.CaptureFixture[str]) -> None:
    TerminalDisplay().notice("早安簡報", "早安。\n天氣：晴。")
    assert "[早安簡報] 早安。\n  天氣：晴。" in capsys.readouterr().out


def test_scheduler_lock_allows_only_one_holder(tmp_path: Path) -> None:
    first = SchedulerLock(tmp_path)
    second = SchedulerLock(tmp_path)
    assert first.acquire()
    assert first.acquire()  # 同一個物件重複拿不會卡住自己
    assert not second.acquire()
    first.release()
    assert second.acquire()
    second.release()


def test_scheduler_lock_blocks_other_process(tmp_path: Path) -> None:
    lock = SchedulerLock(tmp_path)
    assert lock.acquire()
    try:
        code = (
            "import sys; from pathlib import Path;"
            "from jarvis.scheduler.lock import SchedulerLock;"
            "print(SchedulerLock(Path(sys.argv[1])).acquire())"
        )
        result = subprocess.run(
            [sys.executable, "-c", code, str(tmp_path)],
            capture_output=True,
            text=True,
            check=True,
            cwd=Path(__file__).resolve().parents[1],
        )
        assert result.stdout.strip() == "False"
    finally:
        lock.release()


@pytest.mark.parametrize("lines", [["", ""], ["hello\n", "quit\n"], ["quit\r\n"]])
def test_read_commands_returns_on_quit_or_eof(lines: list[str]) -> None:
    feed = iter(lines)
    chat = DesktopChat(JsonDisplay(io.StringIO()), idle_limit_s=1200)
    asyncio.run(asyncio.wait_for(chat.read_commands(lambda: next(feed)), timeout=5))


class FakeBrain(Brain):
    """照劇本回事件；劇本裡的 PermissionRequest 會真的去問 ask_permission。"""

    def __init__(self, ask_permission: AskPermission, script: list[Any]) -> None:
        self.ask_permission = ask_permission
        self.script = script
        self.started = 0
        self.closed = 0
        self.asked: list[str] = []
        self.decisions: list[PermissionDecision] = []

    async def start(self) -> None:
        self.started += 1

    async def ask(self, text: str) -> AsyncIterator[BrainEvent]:
        self.asked.append(text)
        for item in self.script:
            if isinstance(item, PermissionRequest):
                self.decisions.append(await self.ask_permission(item))
            elif isinstance(item, Exception):
                raise item
            else:
                yield item

    async def reset(self) -> None:
        self.asked.append("/clear")

    async def close(self) -> None:
        self.closed += 1


def _events(stream: io.StringIO) -> list[dict[str, Any]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


async def _wait_for(stream: io.StringIO, kind: str, count: int = 1) -> dict[str, Any]:
    for _ in range(200):
        found = [e for e in _events(stream) if e["type"] == kind]
        if len(found) >= count:
            return found[count - 1]
        await asyncio.sleep(0.01)
    raise AssertionError(f"等不到 {kind}：{_events(stream)}")


def _say(text: str) -> str:
    return json.dumps({"type": "say", "text": text})


async def _run_chat(
    script: list[Any], steps: Any, idle_limit_s: float = 1200
) -> tuple[list[dict[str, Any]], list[FakeBrain]]:
    stream = io.StringIO()
    chat = DesktopChat(JsonDisplay(stream), idle_limit_s=idle_limit_s)
    brains: list[FakeBrain] = []

    def factory(ask: AskPermission) -> Brain:
        brains.append(FakeBrain(ask, script))
        return brains[-1]

    task = asyncio.create_task(chat.run(factory))
    try:
        await steps(chat, stream)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await chat.close()
    return _events(stream), brains


def test_say_streams_answer_and_timing() -> None:
    script = [
        TextDelta("現在"),
        ToolUse("mcp__jarvis__now", {}),
        TextDelta("九點"),
        TurnDone("現在九點"),
    ]

    async def steps(chat: DesktopChat, stream: io.StringIO) -> None:
        await _wait_for(stream, "chat_ready")
        chat.handle_line(_say("幾點了"))
        await _wait_for(stream, "turn_done")

    events, brains = asyncio.run(_run_chat(script, steps))
    kinds = [e["type"] for e in events]
    assert kinds == ["chat_ready", "text", "tool", "text", "turn_done"]
    assert events[2]["name"] == "mcp__jarvis__now"
    assert events[-1]["is_error"] is False and "完成" in events[-1]["timing"]
    assert brains[0].asked == ["幾點了"]


def test_successful_turns_are_recorded_for_search() -> None:
    script = [ToolUse("WebSearch", {"query": "拉麵"}), TextDelta("一蘭"), TurnDone("一蘭")]
    recorded: list[tuple[str, str, list[str]]] = []

    async def steps(chat: DesktopChat, stream: io.StringIO) -> None:
        chat.record = lambda text, answer, tools: recorded.append((text, answer, tools))
        await _wait_for(stream, "chat_ready")
        chat.handle_line(_say("推薦拉麵"))
        await _wait_for(stream, "turn_done")
        brain = chat.brain
        assert isinstance(brain, FakeBrain)
        brain.script = [TurnDone("額度用完", is_error=True)]
        chat.handle_line(_say("再一次"))
        await _wait_for(stream, "turn_done", 2)

    asyncio.run(_run_chat(script, steps))
    assert recorded == [("推薦拉麵", "一蘭", ["WebSearch"])]


def test_memory_notice_after_successful_remember_and_forget() -> None:
    remembered = json.dumps({"status": "remembered", "id": 3, "text": "使用者喝咖啡不加糖"})
    forgotten = json.dumps({"forgotten": [{"id": 1, "text": "甲"}], "not_found": []})
    script = [
        ToolUse("mcp__jarvis__remember", {"text": "模型給的參數"}, "t1"),
        ToolResult("t1", False, remembered),
        ToolUse("mcp__jarvis__forget", {"memory_ids": [1]}, "t2"),
        ToolResult("t2", True, "使用者拒絕"),
        ToolUse("mcp__jarvis__forget", {"memory_ids": [1]}, "t3"),
        ToolResult("t3", False, forgotten),
        TurnDone("好"),
    ]

    async def steps(chat: DesktopChat, stream: io.StringIO) -> None:
        await _wait_for(stream, "chat_ready")
        chat.handle_line(_say("記住我喝咖啡不加糖，然後忘記甲"))
        await _wait_for(stream, "turn_done")

    events, _ = asyncio.run(_run_chat(script, steps))
    notices = [e for e in events if e["type"] == "memory"]
    assert [n["text"] for n in notices] == ["已記住：使用者喝咖啡不加糖", "已忘記：甲"]
    assert notices[0]["warning"] is None


def test_memory_notice_carries_capacity_warning_and_ignores_bad_results() -> None:
    content = json.dumps({"text": "甲", "note": "長期記憶快滿了"})
    assert memory_notice("mcp__jarvis__remember", content) == {
        "text": "已記住：甲",
        "warning": "長期記憶快滿了",
    }
    assert memory_notice("mcp__jarvis__remember", "不是 JSON") is None
    assert memory_notice("mcp__jarvis__forget", json.dumps({"forgotten": []})) is None


def test_permission_round_trip_allow_and_deny() -> None:
    request = PermissionRequest(
        "Bash", {"command": "shutdown /s"}, title="關機", description="會關機", reason="要先問"
    )
    script = [request, TurnDone("好")]

    async def steps(chat: DesktopChat, stream: io.StringIO) -> None:
        chat.handle_line(_say("關機"))
        first = await _wait_for(stream, "permission_request")
        assert first["form"] == "permission" and first["title"] == "關機"
        assert first["description"] == "會關機" and "shutdown" in first["detail"]
        assert first["reason"] == "要先問"
        chat.handle_line(json.dumps({"type": "permission", "id": first["id"], "allow": True}))
        await _wait_for(stream, "turn_done")
        chat.handle_line(_say("再關一次"))
        second = await _wait_for(stream, "permission_request", 2)
        assert second["id"] != first["id"]
        chat.handle_line(json.dumps({"type": "permission", "id": second["id"], "allow": False}))
        await _wait_for(stream, "turn_done", 2)

    _, brains = asyncio.run(_run_chat(script, steps))
    first, second = brains[0].decisions
    assert first.allow and first.updated_input is None
    assert not second.allow and second.message


def test_question_answers_go_into_updated_input() -> None:
    questions = [
        {
            "header": "格式",
            "question": "要哪種格式？",
            "multiSelect": False,
            "options": [{"label": "PDF", "description": "可列印"}, {"label": "Word"}],
        }
    ]
    script = [PermissionRequest("AskUserQuestion", {"questions": questions}), TurnDone("好")]

    async def steps(chat: DesktopChat, stream: io.StringIO) -> None:
        chat.handle_line(_say("匯出"))
        asked = await _wait_for(stream, "permission_request")
        assert asked["form"] == "question"
        assert asked["questions"][0]["options"][1] == {"label": "Word", "description": ""}
        reply = {
            "type": "permission",
            "id": asked["id"],
            "allow": True,
            "answers": {"要哪種格式？": "PDF"},
        }
        chat.handle_line(json.dumps(reply))
        await _wait_for(stream, "turn_done")

    _, brains = asyncio.run(_run_chat(script, steps))
    decision = brains[0].decisions[0]
    assert decision.allow and decision.updated_input is not None
    assert decision.updated_input["answers"] == {"要哪種格式？": "PDF"}
    assert decision.updated_input["questions"] == questions


def test_close_denies_pending_permission() -> None:
    stream = io.StringIO()
    chat = DesktopChat(JsonDisplay(stream), idle_limit_s=1200)

    async def scenario() -> PermissionDecision:
        waiting = asyncio.create_task(chat.ask_permission(PermissionRequest("Bash", {})))
        await _wait_for(stream, "permission_request")
        await chat.close()
        return await waiting

    decision = asyncio.run(scenario())
    assert not decision.allow and "視窗" in decision.message


def test_unknown_or_stale_commands_only_warn() -> None:
    stream = io.StringIO()
    chat = DesktopChat(JsonDisplay(stream), idle_limit_s=1200)
    assert chat.handle_line("不是 JSON")
    assert chat.handle_line(json.dumps({"type": "dance"}))
    assert chat.handle_line(json.dumps({"type": "permission", "id": "p99", "allow": True}))
    assert chat.handle_line(json.dumps({"type": "say", "text": "   "}))
    assert not chat.handle_line("quit")
    assert [e["type"] for e in _events(stream)] == ["warning", "warning", "warning"]


def test_reset_words_and_idle_clear_conversation() -> None:
    script = [TurnDone("好")]

    async def steps(chat: DesktopChat, stream: io.StringIO) -> None:
        chat.handle_line(_say("新任務"))
        await _wait_for(stream, "turn_done")
        chat.handle_line(_say("你好"))
        await _wait_for(stream, "turn_done", 2)

    # 閒置上限 0：第二句前已經算閒置太久
    events, brains = asyncio.run(_run_chat(script, steps, idle_limit_s=0))
    resets = [e["reason"] for e in events if e["type"] == "reset"]
    assert resets == ["user", "idle"]
    assert brains[0].asked == ["/clear", "/clear", "你好"]


def test_brain_failure_reports_and_restarts_on_next_say() -> None:
    script = [TextDelta("我"), BrainError("Claude Code 意外結束")]

    async def steps(chat: DesktopChat, stream: io.StringIO) -> None:
        chat.handle_line(_say("你好"))
        await _wait_for(stream, "chat_error")
        chat.handle_line(_say("還在嗎"))
        await _wait_for(stream, "chat_error", 2)

    events, brains = asyncio.run(_run_chat(script, steps))
    assert len(brains) == 2  # 失效後下一句重新建立
    assert brains[0].closed == 1
    assert "下一句會重新啟動" in [e for e in events if e["type"] == "chat_error"][0]["text"]


def test_start_failure_reports_chat_error() -> None:
    class BrokenBrain(FakeBrain):
        async def start(self) -> None:
            raise BrainError("找不到 claude 指令")

    async def scenario() -> list[dict[str, Any]]:
        stream = io.StringIO()
        chat = DesktopChat(JsonDisplay(stream), idle_limit_s=1200)
        task = asyncio.create_task(chat.run(lambda ask: BrokenBrain(ask, [])))
        await _wait_for(stream, "chat_error")
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return _events(stream)

    events = asyncio.run(scenario())
    assert events[0]["type"] == "chat_error" and "找不到 claude" in events[0]["text"]
