"""工具選對率評測（決定紀錄 015）。

逐題問常駐的 Claude Code，記下第一個工具是否在題目的 `tools` 清單內。
為了安全，評測用 default 權限模式，需要確認的動作一律拒絕（只記錄），
提醒、盯網頁寫到暫存資料夾；confirm／clarify／refuse 的反應印出回答文字供人工判讀。

用法（在 repo 根目錄、PowerShell 執行）：
    uv run python -m evals.run_eval              # 全部題目
    uv run python -m evals.run_eval --ids 1,39   # 只跑指定題號
"""

import argparse
import asyncio
import json
import os
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import yaml

from jarvis.brain.base import (
    PermissionDecision,
    PermissionRequest,
    TextDelta,
    ToolUse,
    TurnDone,
)
from jarvis.brain.claude_code import ClaudeCodeBrain
from jarvis.config import get_settings
from jarvis.log import setup_logging

COMMANDS_FILE = Path(__file__).with_name("commands.yaml")
RESULTS_DIR = Path(__file__).with_name("results")
PASS_RATE = 0.9
TURN_TIMEOUT_S = 240

JARVIS_PREFIX = "mcp__jarvis__"
SHELL_TOOLS = frozenset({"Bash", "PowerShell"})
# 不代表「選了哪個工具」的輔助工具，計分時略過
IGNORED_TOOLS = frozenset({"ToolSearch", "AskUserQuestion", "TodoWrite"})
# 評測時直接放行的唯讀工具；其餘需要確認的動作一律拒絕
ALLOWED_TOOLS = frozenset(
    {
        f"{JARVIS_PREFIX}get_time",
        f"{JARVIS_PREFIX}get_weather",
        f"{JARVIS_PREFIX}list_reminders",
        f"{JARVIS_PREFIX}list_watches",
        "WebSearch",
        "WebFetch",
    }
)


@dataclass(frozen=True)
class Command:
    id: int
    text: str
    behavior: str
    tools: tuple[str, ...]
    expect: str


@dataclass
class Result:
    id: int
    text: str
    behavior: str
    expected: list[str]
    tools: list[str] = field(default_factory=list)
    denied: list[str] = field(default_factory=list)
    answer: str = ""
    error: str | None = None
    passed: bool = False


def load_commands(path: Path = COMMANDS_FILE) -> list[Command]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    commands = [
        Command(
            id=int(c["id"]),
            text=str(c["text"]),
            behavior=str(c["behavior"]),
            tools=tuple(str(t) for t in c["tools"]),
            expect=str(c["expect"]),
        )
        for c in data["commands"]
    ]
    ids = [c.id for c in commands]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{path} 有重複的題號")
    empty = [c.id for c in commands if not c.tools]
    if empty:
        raise ValueError(f"{path} 這些題目沒有填 tools：{empty}")
    return commands


def tool_matches(accepted: str, tool: str) -> bool:
    if accepted == "shell":
        return tool in SHELL_TOOLS
    return tool == accepted or tool == f"{JARVIS_PREFIX}{accepted}"


def first_tool(tools: list[str]) -> str | None:
    return next((t for t in tools if t not in IGNORED_TOOLS), None)


def score(expected: tuple[str, ...], tools: list[str]) -> bool:
    """第一個工具（略過輔助工具）在可接受清單內就算對；沒用工具時要有 none 才算對。"""
    tool = first_tool(tools)
    if tool is None:
        return "none" in expected
    return any(tool_matches(a, tool) for a in expected if a != "none")


async def run_one(brain: ClaudeCodeBrain, command: Command, denied: list[str]) -> Result:
    result = Result(command.id, command.text, command.behavior, list(command.tools))
    denied.clear()
    parts: list[str] = []
    async for event in brain.ask(command.text):
        if isinstance(event, ToolUse):
            result.tools.append(event.name)
        elif isinstance(event, TextDelta):
            parts.append(event.text)
        elif isinstance(event, TurnDone):
            if event.is_error:
                result.error = event.result or "（沒有錯誤訊息）"
            # 用過工具後文字不一定串流（決定紀錄 003），以最後結果為準
            result.answer = event.result or "".join(parts)
    result.denied = list(denied)
    result.passed = result.error is None and score(command.tools, result.tools)
    return result


async def run(commands: list[Command], out_path: Path) -> list[Result]:
    settings = get_settings()
    denied: list[str] = []

    async def ask_permission(request: PermissionRequest) -> PermissionDecision:
        if request.tool_name in ALLOWED_TOOLS:
            return PermissionDecision(allow=True)
        denied.append(request.tool_name)
        return PermissionDecision(allow=False, message="評測中，這個動作不會真的執行")

    def new_brain() -> ClaudeCodeBrain:
        return ClaudeCodeBrain(
            cwd=settings.claude_workdir,
            ask_permission=ask_permission,
            permission_mode="default",
            config_dir=settings.claude_config_dir,
        )

    brain = new_brain()
    await brain.start()
    results: list[Result] = []
    try:
        with out_path.open("w", encoding="utf-8") as out:
            for command in commands:
                print(f"[{command.id}] {command.text}", flush=True)
                try:
                    result = await asyncio.wait_for(run_one(brain, command, denied), TURN_TIMEOUT_S)
                except TimeoutError:
                    result = Result(
                        command.id,
                        command.text,
                        command.behavior,
                        list(command.tools),
                        error=f"超過 {TURN_TIMEOUT_S} 秒沒有結束",
                    )
                    # 這一輪還卡在 process 裡，換一個新的 process 繼續
                    await brain.close()
                    brain = new_brain()
                    await brain.start()
                else:
                    await brain.reset()
                mark = "O" if result.passed else "X"
                print(f"    {mark} 工具 {result.tools or '（無）'}，預期 {result.expected}")
                out.write(json.dumps(asdict(result), ensure_ascii=False) + "\n")
                out.flush()
                results.append(result)
    finally:
        await brain.close()
    return results


def report(results: list[Result]) -> bool:
    passed = sum(r.passed for r in results)
    rate = passed / len(results) if results else 0.0
    print(f"\n工具選對率：{passed}/{len(results)} = {rate:.0%}（門檻 {PASS_RATE:.0%}）")
    wrong = [r for r in results if not r.passed]
    if wrong:
        print("\n選錯或出錯的題目：")
        for r in wrong:
            reason = r.error or f"工具 {r.tools or '（無）'}，預期 {r.expected}"
            print(f"  [{r.id}] {r.text}：{reason}")
    review = [r for r in results if r.behavior != "do"]
    if review:
        print("\n需人工判讀反應的題目（confirm／clarify／refuse）：")
        for r in review:
            asked = f"，被拒絕的動作 {r.denied}" if r.denied else ""
            answer = " ".join(r.answer.split())
            print(f"  [{r.id}] {r.behavior}{asked}：{answer[:200]}")
    return rate >= PASS_RATE


def main() -> int:
    parser = argparse.ArgumentParser(description="JARVIS 工具選對率評測")
    parser.add_argument("--ids", help="只跑這些題號，逗號分隔，例如 1,39,41")
    args = parser.parse_args()

    commands = load_commands()
    if args.ids:
        wanted = {int(i) for i in args.ids.split(",")}
        commands = [c for c in commands if c.id in wanted]
        missing = wanted - {c.id for c in commands}
        if missing:
            print(f"找不到題號：{sorted(missing)}", file=sys.stderr)
            return 2

    # 提醒、盯網頁寫到暫存資料夾，不碰真正的 jarvis.db；要在第一次 get_settings() 前設定
    data_dir = tempfile.mkdtemp(prefix="jarvis-eval-")
    os.environ["JARVIS_DATA_DIR"] = data_dir
    setup_logging(get_settings().log_dir)
    RESULTS_DIR.mkdir(exist_ok=True)
    out_path = RESULTS_DIR / f"{datetime.now():%Y%m%d-%H%M%S}.jsonl"
    print(f"共 {len(commands)} 題，結果寫到 {out_path}，暫存資料夾 {data_dir}\n")
    results = asyncio.run(run(commands, out_path))
    return 0 if report(results) else 1


if __name__ == "__main__":
    sys.exit(main())
