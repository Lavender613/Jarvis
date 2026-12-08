import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Coroutine
from datetime import datetime, timedelta
from datetime import time as clock_time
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
from jarvis.config import Settings, get_settings
from jarvis.log import TurnRecord, log_event, setup_logging
from jarvis.memory.context import store_context
from jarvis.scheduler.briefing import JOB_NAME as BRIEFING_JOB
from jarvis.scheduler.briefing import briefing_agenda, briefing_weather, compose_briefing
from jarvis.scheduler.jobs import ON_TIME_WITHIN_S, DailyRunStore, watch_daily
from jarvis.scheduler.lock import SchedulerLock
from jarvis.scheduler.meetings import MeetingAlertStore, watch_meetings
from jarvis.scheduler.notify import show_toast
from jarvis.scheduler.reminders import DB_FILE, Reminder, ReminderStore, watch_reminders
from jarvis.scheduler.watches import Watch, WatchStore, watch_pages
from jarvis.tools import gcal
from jarvis.tools.gcal import AgendaItem, TimeRange
from jarvis.ui.display import TERMINAL, Display, JsonDisplay

EXIT_WORDS = {"exit", "quit", "離開", "結束"}
YES_WORDS = {"y", "yes", "是", "好", "可以"}
# 整句完全相符才清空，句子裡只是提到這些字不算
RESET_WORDS = {"新任務", "重新開始", "new task"}
_TRAILING_PUNCT = "。！!.?？ "


def _timing(fields: dict[str, Any]) -> str:
    def sec(key: str) -> str:
        value = fields.get(key)
        return f"{value:.1f} 秒" if value is not None else "—"

    parts = [f"首字 {sec('first_text_s')}", f"完成 {sec('total_s')}"]
    if fields["permissions"]:
        parts.append(f"其中等你確認 {sec('permission_wait_s')}")
    if fields["is_error"]:
        parts.append("（失敗）")
    return "，".join(parts)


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


class Conversation:
    """保存目前這一輪的紀錄，讓權限確認也能記進同一輪。"""

    def __init__(self) -> None:
        self.turn: TurnRecord | None = None

    async def ask_permission(self, request: PermissionRequest) -> PermissionDecision:
        start = time.perf_counter()
        decision = await asyncio.to_thread(decide_in_terminal, request)
        if self.turn is not None:
            self.turn.on_permission(request, decision, time.perf_counter() - start)
        return decision


def reset_reason(text: str, idle_s: float | None, idle_limit_s: float) -> str | None:
    """判斷送出這句話前要不要清空對話：使用者要求回 user，閒置太久回 idle。"""
    if text.strip().rstrip(_TRAILING_PUNCT).lower() in RESET_WORDS:
        return "user"
    if idle_s is not None and idle_s >= idle_limit_s:
        return "idle"
    return None


async def _reset(brain: Brain, reason: str) -> None:
    start = time.perf_counter()
    await brain.reset()
    log_event("reset", reason=reason, duration_s=round(time.perf_counter() - start, 3))


async def chat(brain: Brain, conversation: Conversation, idle_limit_s: float) -> None:
    # 上一輪結束的時間；開口時才檢查閒置，不另外跑計時器
    last_turn_end: float | None = None
    while True:
        try:
            text = (await asyncio.to_thread(input, "\n你：")).strip()
        except EOFError:
            return
        if not text:
            continue
        if text.lower() in EXIT_WORDS:
            return

        idle_s = None if last_turn_end is None else time.monotonic() - last_turn_end
        reason = reset_reason(text, idle_s, idle_limit_s)
        if reason is not None:
            await _reset(brain, reason)
        if reason == "user":
            print("JARVIS：（已清空對話）")
            last_turn_end = time.monotonic()
            continue
        if reason == "idle":
            print("  [閒置太久，已清空對話]")

        turn = conversation.turn = TurnRecord(text)
        print("JARVIS：", end="", flush=True)
        try:
            async for event in brain.ask(text):
                turn.on_event(event)
                if isinstance(event, TextDelta):
                    print(event.text, end="", flush=True)
                elif isinstance(event, ToolUse):
                    print(f"\n  [工具] {event.name} {_summarize(event.input)}", flush=True)
                elif isinstance(event, TurnDone):
                    fields = turn.fields(
                        is_error=event.is_error, claude_ms=event.duration_ms, answer=event.result
                    )
                    log_event("turn", **fields)
                    if event.is_error and event.result:
                        print(f"\n錯誤：{event.result}", end="")
                    print(f"\n  [計時] {_timing(fields)}")
        except BrainError as err:
            log_event("turn_failed", **turn.fields(is_error=True, claude_ms=None), error=str(err))
            raise
        finally:
            conversation.turn = None
            last_turn_end = time.monotonic()


def _toast_failed(display: Display, err: Exception, **fields: Any) -> None:
    # 終端機或桌面視窗已經顯示內容，通知失敗只回報、不中斷
    log_event("toast_failed", error=str(err), **fields)
    display.warn(f"Windows 通知失敗：{err}")


def notify_reminder(
    reminder: Reminder,
    missed: bool,
    toast: Callable[[str, str], None],
    display: Display = TERMINAL,
) -> None:
    """提醒到期：顯示出來並跳 Windows 通知。"""
    due = reminder.due_local.strftime("%m/%d %H:%M" if missed else "%H:%M")
    label = f"錯過的提醒，原定 {due}" if missed else f"提醒 {due}"
    display.notice(label, reminder.message)
    try:
        toast(f"JARVIS {label}", reminder.message)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as err:
        _toast_failed(display, err, id=reminder.id)


def notify_briefing(
    scheduled: datetime,
    late_s: float,
    store: ReminderStore,
    toast: Callable[[str, str], None],
    weather: Callable[[datetime], str],
    agenda: Callable[[datetime], str],
    display: Display = TERMINAL,
) -> None:
    """早安簡報時間到：顯示出來並跳 Windows 通知；晚送時標明晚了多久。

    weather、agenda 傳入目前時間、回傳天氣與今天行程的文字（查不到時是原因），
    在執行緒裡呼叫，連網不會卡住對話。
    """
    now = datetime.now().astimezone()
    body = compose_briefing(now, store.pending(), weather(now), agenda(now))
    label = "早安簡報"
    if late_s > ON_TIME_WITHIN_S:
        label += f"（原定 {scheduled:%H:%M}，晚了 {round(late_s / 60)} 分鐘）"
    display.notice(label, body)
    try:
        toast(f"JARVIS {label}", body)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as err:
        _toast_failed(display, err, job=BRIEFING_JOB)


def notify_meeting(
    item: AgendaItem,
    minutes_left: float,
    toast: Callable[[str, str], None],
    display: Display = TERMINAL,
) -> None:
    """行程快開始了：顯示出來並跳 Windows 通知。"""
    title = f"行程提醒 {item.start:%H:%M}"
    body = f"{item.title}（約 {max(round(minutes_left), 1)} 分鐘後開始）"
    if item.location:
        body += f"\n地點：{item.location}"
    display.notice(title, body)
    try:
        toast(f"JARVIS {title}", body)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as err:
        _toast_failed(display, err, event_id=item.id)


def notify_watch(
    watch: Watch,
    change: str,
    toast: Callable[[str, str], None],
    display: Display = TERMINAL,
) -> None:
    """盯的網頁有變化（或連續抓不到）：顯示出來並跳 Windows 通知。"""
    title = f"網頁變化：{watch.label}"
    display.notice(title, f"{change}\n{watch.url}")
    try:
        toast(f"JARVIS {title}", change)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as err:
        _toast_failed(display, err, watch_id=watch.id)


def _watcher_stopped(
    kind: str, label: str, display: Display
) -> Callable[[asyncio.Task[None]], None]:
    def on_done(task: asyncio.Task[None]) -> None:
        if task.cancelled():
            return
        err = task.exception()
        if err is not None:
            log_event(f"{kind}_watcher_failed", error=repr(err))
            display.warn(f"{label}停止運作：{err!r}，重新啟動 JARVIS 才會恢復")

    return on_done


def start_schedulers(settings: Settings, display: Display) -> list[asyncio.Task[None]]:
    """啟動提醒、早安簡報、盯網頁、行程提醒；回傳的 task 在結束時要 cancel。"""
    store = ReminderStore(settings.data_dir / DB_FILE)
    api_key = settings.cwa_api_key.get_secret_value() if settings.cwa_api_key else None

    def briefing_weather_now(now: datetime) -> str:
        return briefing_weather(settings.home_location, api_key, now)

    def fetch_agenda(start: datetime, end: datetime) -> list[AgendaItem]:
        service = gcal.calendar_service(settings.data_dir)
        return gcal.agenda(service, settings.google_calendar_id, TimeRange(start, end))

    def briefing_agenda_now(now: datetime) -> str:
        midnight = datetime.combine(now.date(), clock_time(), tzinfo=now.tzinfo)
        return briefing_agenda(lambda: fetch_agenda(midnight, midnight + timedelta(days=1)))

    jobs: list[tuple[str, str, Coroutine[Any, Any, None]]] = [
        (
            "reminder",
            "提醒功能",
            watch_reminders(
                store, lambda r, missed: notify_reminder(r, missed, show_toast, display)
            ),
        ),
        (
            "briefing",
            "早安簡報",
            watch_daily(
                BRIEFING_JOB,
                settings.briefing_time,
                DailyRunStore(settings.data_dir / DB_FILE),
                lambda scheduled, late_s: notify_briefing(
                    scheduled,
                    late_s,
                    store,
                    show_toast,
                    briefing_weather_now,
                    briefing_agenda_now,
                    display,
                ),
            ),
        ),
        (
            "page",
            "盯網頁功能",
            watch_pages(
                WatchStore(settings.data_dir / DB_FILE),
                lambda watch, change: notify_watch(watch, change, show_toast, display),
            ),
        ),
        (
            "meeting",
            "行程提醒",
            watch_meetings(
                fetch_agenda,
                MeetingAlertStore(settings.data_dir / DB_FILE),
                lambda item, minutes_left: notify_meeting(item, minutes_left, show_toast, display),
                lambda error: display.warn(f"行程提醒暫時查不到行程：{error}"),
                settings.meeting_remind_minutes,
            ),
        ),
    ]
    tasks: list[asyncio.Task[None]] = []
    for kind, label, job in jobs:
        task = asyncio.create_task(job)
        task.add_done_callback(_watcher_stopped(kind, label, display))
        tasks.append(task)
    return tasks


async def run() -> None:
    settings = get_settings()
    log_path = setup_logging(settings.log_dir)
    conversation = Conversation()
    brain = ClaudeCodeBrain(
        cwd=settings.claude_workdir,
        ask_permission=conversation.ask_permission,
        permission_mode=settings.claude_permission_mode,
        config_dir=settings.claude_config_dir,
        memory_context=store_context(settings.data_dir / DB_FILE),
    )
    mode = settings.claude_permission_mode or "Claude Code 預設"
    config_dir = settings.claude_config_dir or "沿用目前環境"
    print(
        f"J.A.R.V.I.S. 啟動中（工作資料夾 {settings.claude_workdir}，權限模式 {mode}，"
        f"Claude 設定資料夾 {config_dir}）…"
    )
    log_event(
        "start",
        brain="claude_code",
        workdir=str(settings.claude_workdir),
        permission_mode=settings.claude_permission_mode,
        config_dir=str(settings.claude_config_dir) if settings.claude_config_dir else None,
    )
    await brain.start()
    print(f"已就緒。輸入 exit 離開。日誌：{log_path}")
    lock = SchedulerLock(settings.data_dir)
    tasks: list[asyncio.Task[None]] = []
    if lock.acquire():
        tasks = start_schedulers(settings, TERMINAL)
    else:
        # 桌面外殼已在背景跑排程，這裡只對話，避免同一個提醒送兩次
        log_event("schedulers_skipped", reason="locked")
        print("  [提醒、簡報等排程由背景的 JARVIS 負責，這個視窗只對話]")
    try:
        await chat(brain, conversation, settings.idle_reset_minutes * 60)
    finally:
        for task in tasks:
            task.cancel()
        lock.release()
        await brain.close()
        log_event("stop")


async def wait_for_quit(read_line: Callable[[], str]) -> None:
    """背景模式等桌面外殼叫它結束：收到 quit 或標準輸入關閉（外殼結束）就返回。"""
    while True:
        line = await asyncio.to_thread(read_line)
        if not line or line.strip() == "quit":
            return


async def run_background() -> int:
    """桌面外殼啟動的背景模式（決定紀錄 025）：只跑排程，通知以 JSON 輸出到標準輸出。"""
    settings = get_settings()
    setup_logging(settings.log_dir)
    display = JsonDisplay()
    lock = SchedulerLock(settings.data_dir)
    if not lock.acquire():
        log_event("background_refused", reason="locked")
        display.emit("error", text="已經有另一個 JARVIS 在跑提醒與排程，背景模式不啟動")
        return 1
    log_event("start", mode="background")
    tasks = start_schedulers(settings, display)
    display.emit("ready", pid=os.getpid())
    try:
        await wait_for_quit(sys.stdin.readline)
    finally:
        for task in tasks:
            task.cancel()
        lock.release()
        log_event("stop", mode="background")
        display.emit("stopped")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="jarvis")
    parser.add_argument(
        "--background",
        action="store_true",
        help="給桌面外殼用：不開對話，只跑提醒與排程，通知以 JSON 輸出",
    )
    args = parser.parse_args()
    if args.background:
        raise SystemExit(asyncio.run(run_background()))
    try:
        asyncio.run(run())
    except BrainError as err:
        print(f"\n錯誤：{err}")
        raise SystemExit(1) from err
    except KeyboardInterrupt:
        print("\n已中斷。")


if __name__ == "__main__":
    main()
