import asyncio
import json
import time
from collections.abc import Callable
from typing import Any

from jarvis.brain.base import (
    Brain,
    BrainError,
    PermissionDecision,
    PermissionRequest,
    TextDelta,
    ToolUse,
    TurnDone,
)
from jarvis.brain.claude_code import ClaudeCodeBrain
from jarvis.config import get_settings

EXIT_WORDS = {"exit", "quit", "離開", "結束"}
YES_WORDS = {"y", "yes", "是", "好", "可以"}


def _summarize(data: dict[str, Any], limit: int = 120) -> str:
    detail = json.dumps(data, ensure_ascii=False)
    return detail if len(detail) <= limit else detail[: limit - 3] + "..."


def _answer_question(question: dict[str, Any], read: Callable[[str], str]) -> str:
    """問一題 AskUserQuestion；輸入選項編號或直接打字，複選用逗號分隔。"""
    options = question.get("options", [])
    multi = bool(question.get("multiSelect"))
    print(f"\n  [問題] {question.get('header', '')}：{question.get('question', '')}")
    for i, option in enumerate(options, 1):
        desc = option.get("description")
        print(f"    {i}. {option.get('label', '')}" + (f"（{desc}）" if desc else ""))
    hint = "輸入編號（可用逗號複選），或直接打字回答" if multi else "輸入編號，或直接打字回答"
    reply = read(f"  {hint}：").strip()
    parts = [x.strip() for x in reply.split(",")] if multi else [reply]
    labels = [
        options[int(x) - 1].get("label", x) if x.isdigit() and 1 <= int(x) <= len(options) else x
        for x in parts
        if x
    ]
    return ", ".join(labels)


def decide_in_terminal(
    request: PermissionRequest, read: Callable[[str], str] = input
) -> PermissionDecision:
    """在終端機把 Claude Code 的權限確認或提問轉給使用者。"""
    if request.tool_name == "AskUserQuestion":
        questions = request.input.get("questions", [])
        answers = {q.get("question", ""): _answer_question(q, read) for q in questions}
        return PermissionDecision(allow=True, updated_input={**request.input, "answers": answers})

    print(f"\n  [需要確認] {request.title or request.tool_name}")
    if request.description:
        print(f"  說明：{request.description}")
    print(f"  參數：{_summarize(request.input, 300)}")
    reply = read("  允許嗎？（y／n）").strip().lower()
    if reply in YES_WORDS:
        return PermissionDecision(allow=True)
    return PermissionDecision(allow=False, message="使用者拒絕了這個動作")


async def ask_permission(request: PermissionRequest) -> PermissionDecision:
    return await asyncio.to_thread(decide_in_terminal, request)


async def chat(brain: Brain) -> None:
    while True:
        try:
            text = (await asyncio.to_thread(input, "\n你：")).strip()
        except EOFError:
            return
        if not text:
            continue
        if text.lower() in EXIT_WORDS:
            return

        start = time.perf_counter()
        first: float | None = None
        print("JARVIS：", end="", flush=True)
        async for event in brain.ask(text):
            if first is None:
                first = time.perf_counter() - start
            if isinstance(event, TextDelta):
                print(event.text, end="", flush=True)
            elif isinstance(event, ToolUse):
                print(f"\n  [工具] {event.name} {_summarize(event.input)}", flush=True)
            elif isinstance(event, TurnDone):
                total = time.perf_counter() - start
                status = "（失敗）" if event.is_error else ""
                if event.is_error and event.result:
                    print(f"\n錯誤：{event.result}", end="")
                print(f"\n  [計時] 首個回應 {first:.1f} 秒，完成 {total:.1f} 秒{status}")


async def run() -> None:
    settings = get_settings()
    brain = ClaudeCodeBrain(
        cwd=settings.claude_workdir,
        ask_permission=ask_permission,
        permission_mode=settings.claude_permission_mode,
    )
    mode = settings.claude_permission_mode or "Claude Code 預設"
    print(f"J.A.R.V.I.S. 啟動中（工作資料夾 {settings.claude_workdir}，權限模式 {mode}）…")
    await brain.start()
    print("已就緒。輸入 exit 離開。")
    try:
        await chat(brain)
    finally:
        await brain.close()


def main() -> None:
    try:
        asyncio.run(run())
    except BrainError as err:
        print(f"\n錯誤：{err}")
        raise SystemExit(1) from err
    except KeyboardInterrupt:
        print("\n已中斷。")


if __name__ == "__main__":
    main()
