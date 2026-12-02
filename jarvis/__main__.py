import asyncio
import json
import time

from jarvis.brain.base import Brain, BrainError, TextDelta, ToolUse, TurnDone
from jarvis.brain.claude_code import ClaudeCodeBrain
from jarvis.config import get_settings

EXIT_WORDS = {"exit", "quit", "離開", "結束"}


def _summarize(tool: ToolUse) -> str:
    detail = json.dumps(tool.input, ensure_ascii=False)
    return detail if len(detail) <= 120 else detail[:117] + "..."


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
                print(f"\n  [工具] {event.name} {_summarize(event)}", flush=True)
            elif isinstance(event, TurnDone):
                total = time.perf_counter() - start
                status = "（失敗）" if event.is_error else ""
                if event.is_error and event.result:
                    print(f"\n錯誤：{event.result}", end="")
                print(f"\n  [計時] 首個回應 {first:.1f} 秒，完成 {total:.1f} 秒{status}")


async def run() -> None:
    settings = get_settings()
    brain = ClaudeCodeBrain(cwd=settings.claude_workdir)
    print(f"J.A.R.V.I.S. 啟動中（工作資料夾 {settings.claude_workdir}）…")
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
