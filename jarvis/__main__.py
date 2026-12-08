import asyncio
import json
import subprocess
import time
from collections.abc import Callable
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
from jarvis.config import get_settings
from jarvis.log import TurnRecord, log_event, setup_logging
from jarvis.memory.context import store_context
from jarvis.scheduler.briefing import JOB_NAME as BRIEFING_JOB
from jarvis.scheduler.briefing import briefing_agenda, briefing_weather, compose_briefing
from jarvis.scheduler.jobs import ON_TIME_WITHIN_S, DailyRunStore, watch_daily
from jarvis.scheduler.meetings import MeetingAlertStore, watch_meetings
from jarvis.scheduler.notify import show_toast
from jarvis.scheduler.reminders import DB_FILE, Reminder, ReminderStore, watch_reminders
from jarvis.scheduler.watches import Watch, WatchStore, watch_pages
from jarvis.tools import gcal
from jarvis.tools.gcal import AgendaItem, TimeRange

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


def notify_reminder(reminder: Reminder, missed: bool, toast: Callable[[str, str], None]) -> None:
    """提醒到期：印在終端機並跳 Windows 通知。"""
    due = reminder.due_local.strftime("%m/%d %H:%M" if missed else "%H:%M")
    label = f"錯過的提醒，原定 {due}" if missed else f"提醒 {due}"
    print(f"\n  [{label}] {reminder.message}", flush=True)
    try:
        toast(f"JARVIS {label}", reminder.message)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as err:
        # 終端機已經印出提醒，通知失敗只回報、不中斷對話
        log_event("toast_failed", id=reminder.id, error=str(err))
        print(f"  [Windows 通知失敗：{err}]", flush=True)


def notify_briefing(
    scheduled: datetime,
    late_s: float,
    store: ReminderStore,
    toast: Callable[[str, str], None],
    weather: Callable[[datetime], str],
    agenda: Callable[[datetime], str],
) -> None:
    """早安簡報時間到：印在終端機並跳 Windows 通知；晚送時標明晚了多久。

    weather、agenda 傳入目前時間、回傳天氣與今天行程的文字（查不到時是原因），
    在執行緒裡呼叫，連網不會卡住對話。
    """
    now = datetime.now().astimezone()
    body = compose_briefing(now, store.pending(), weather(now), agenda(now))
    label = "早安簡報"
    if late_s > ON_TIME_WITHIN_S:
        label += f"（原定 {scheduled:%H:%M}，晚了 {round(late_s / 60)} 分鐘）"
    print(f"\n  [{label}]\n  " + body.replace("\n", "\n  "), flush=True)
    try:
        toast(f"JARVIS {label}", body)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as err:
        # 終端機已經印出簡報，通知失敗只回報、不中斷對話
        log_event("toast_failed", job=BRIEFING_JOB, error=str(err))
        print(f"  [Windows 通知失敗：{err}]", flush=True)


def notify_meeting(
    item: AgendaItem, minutes_left: float, toast: Callable[[str, str], None]
) -> None:
    """行程快開始了：印在終端機並跳 Windows 通知。"""
    title = f"行程提醒 {item.start:%H:%M}"
    body = f"{item.title}（約 {max(round(minutes_left), 1)} 分鐘後開始）"
    if item.location:
        body += f"\n地點：{item.location}"
    print(f"\n  [{title}] " + body.replace("\n", "\n  "), flush=True)
    try:
        toast(f"JARVIS {title}", body)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as err:
        # 終端機已經印出提醒，通知失敗只回報、不中斷對話
        log_event("toast_failed", event_id=item.id, error=str(err))
        print(f"  [Windows 通知失敗：{err}]", flush=True)


def notify_watch(watch: Watch, change: str, toast: Callable[[str, str], None]) -> None:
    """盯的網頁有變化（或連續抓不到）：印在終端機並跳 Windows 通知。"""
    title = f"網頁變化：{watch.label}"
    print(f"\n  [{title}] {change}\n  {watch.url}", flush=True)
    try:
        toast(f"JARVIS {title}", change)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as err:
        # 終端機已經印出變化，通知失敗只回報、不中斷對話
        log_event("toast_failed", watch_id=watch.id, error=str(err))
        print(f"  [Windows 通知失敗：{err}]", flush=True)


def _watcher_stopped(kind: str, label: str) -> Callable[[asyncio.Task[None]], None]:
    def on_done(task: asyncio.Task[None]) -> None:
        if task.cancelled():
            return
        err = task.exception()
        if err is not None:
            log_event(f"{kind}_watcher_failed", error=repr(err))
            print(f"\n  [{label}停止運作：{err!r}，重新啟動 JARVIS 才會恢復]", flush=True)

    return on_done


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
    store = ReminderStore(settings.data_dir / DB_FILE)
    watcher = asyncio.create_task(
        watch_reminders(store, lambda r, missed: notify_reminder(r, missed, show_toast))
    )
    watcher.add_done_callback(_watcher_stopped("reminder", "提醒功能"))
    api_key = settings.cwa_api_key.get_secret_value() if settings.cwa_api_key else None

    def briefing_weather_now(now: datetime) -> str:
        return briefing_weather(settings.home_location, api_key, now)

    def fetch_agenda(start: datetime, end: datetime) -> list[AgendaItem]:
        service = gcal.calendar_service(settings.data_dir)
        return gcal.agenda(service, settings.google_calendar_id, TimeRange(start, end))

    def briefing_agenda_now(now: datetime) -> str:
        midnight = datetime.combine(now.date(), clock_time(), tzinfo=now.tzinfo)
        return briefing_agenda(lambda: fetch_agenda(midnight, midnight + timedelta(days=1)))

    briefing = asyncio.create_task(
        watch_daily(
            BRIEFING_JOB,
            settings.briefing_time,
            DailyRunStore(settings.data_dir / DB_FILE),
            lambda scheduled, late_s: notify_briefing(
                scheduled, late_s, store, show_toast, briefing_weather_now, briefing_agenda_now
            ),
        )
    )
    briefing.add_done_callback(_watcher_stopped("briefing", "早安簡報"))
    pages = asyncio.create_task(
        watch_pages(
            WatchStore(settings.data_dir / DB_FILE),
            lambda watch, change: notify_watch(watch, change, show_toast),
        )
    )
    pages.add_done_callback(_watcher_stopped("page", "盯網頁功能"))
    meetings = asyncio.create_task(
        watch_meetings(
            fetch_agenda,
            MeetingAlertStore(settings.data_dir / DB_FILE),
            lambda item, minutes_left: notify_meeting(item, minutes_left, show_toast),
            lambda error: print(f"\n  [行程提醒暫時查不到行程：{error}]", flush=True),
            settings.meeting_remind_minutes,
        )
    )
    meetings.add_done_callback(_watcher_stopped("meeting", "行程提醒"))
    try:
        await chat(brain, conversation, settings.idle_reset_minutes * 60)
    finally:
        watcher.cancel()
        briefing.cancel()
        pages.cancel()
        meetings.cancel()
        await brain.close()
        log_event("stop")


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
