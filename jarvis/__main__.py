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
    AskPermission,
    Brain,
    BrainError,
    PermissionDecision,
    PermissionRequest,
    TextDelta,
    ToolResult,
    ToolUse,
    TurnDone,
)
from jarvis.brain.claude_code import ClaudeCodeBrain
from jarvis.config import Settings, get_settings
from jarvis.log import TurnRecord, log_event, setup_logging
from jarvis.memory.context import store_context
from jarvis.memory.conversations import ConversationStore
from jarvis.scheduler.briefing import JOB_NAME as BRIEFING_JOB
from jarvis.scheduler.briefing import briefing_agenda, briefing_weather, compose_briefing
from jarvis.scheduler.jobs import ON_TIME_WITHIN_S, DailyRunStore, watch_daily
from jarvis.scheduler.lock import SchedulerLock
from jarvis.scheduler.meetings import MeetingAlertStore, watch_meetings
from jarvis.scheduler.notify import show_toast
from jarvis.scheduler.reminders import DB_FILE, Reminder, ReminderStore, watch_reminders
from jarvis.scheduler.watches import Watch, WatchStore, watch_pages
from jarvis.settings_io import LiveSettings, SettingError, describe, update
from jarvis.tools import gcal
from jarvis.tools.gcal import AgendaItem, TimeRange
from jarvis.tools.server import SERVER_NAME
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


# 每輪結束時存進對話紀錄：(使用者的話, 回答, 用到的工具)（決定紀錄 033）
RecordTurn = Callable[[str, str, list[str]], None]


def conversation_recorder(
    settings: Settings, keep_days: Callable[[], float], source: str
) -> RecordTurn:
    store = ConversationStore(settings.data_dir / DB_FILE)

    def record(text: str, answer: str, tools: list[str]) -> None:
        try:
            store.add(text, answer, tools, source, keep_days())
        except Exception as err:
            # 存不進去不影響這一輪的回答，但要留下紀錄，之後才知道搜尋為什麼找不到
            log_event("conversation_save_failed", source=source, error=repr(err))

    return record


REMEMBER_TOOL = f"mcp__{SERVER_NAME}__remember"
FORGET_TOOL = f"mcp__{SERVER_NAME}__forget"


def memory_notice(name: str, content: str) -> dict[str, Any] | None:
    """remember／forget 成功後給視窗的提示（決定紀錄 032），讓使用者當下知道記了或忘了什麼。

    內容取自工具結果而不是模型給的參數，顯示的就是資料庫實際存進或刪掉的；結果解析不了就不顯示。
    """
    try:
        result = json.loads(content)
    except json.JSONDecodeError:
        log_event("memory_notice_unparsed", tool=name)
        return None
    if not isinstance(result, dict):
        return None
    if name == REMEMBER_TOOL and result.get("text"):
        return {"text": f"已記住：{result['text']}", "warning": result.get("note")}
    if name == FORGET_TOOL and result.get("forgotten"):
        texts = "；".join(str(m.get("text", "")) for m in result["forgotten"])
        return {"text": f"已忘記：{texts}", "warning": None}
    return None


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
    if request.reason:
        print(f"  原因：{request.reason}")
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


async def chat(
    brain: Brain,
    conversation: Conversation,
    idle_limit_s: Callable[[], float],
    record: RecordTurn | None = None,
) -> None:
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
        reason = reset_reason(text, idle_s, idle_limit_s())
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
                    if record is not None and not event.is_error and event.result:
                        record(text, event.result, turn.tools)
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


def start_schedulers(live: LiveSettings, display: Display) -> list[asyncio.Task[None]]:
    """啟動提醒、早安簡報、盯網頁、行程提醒；回傳的 task 在結束時要 cancel。

    簡報時間、預設縣市、授權碼、提醒分鐘數每次用到時從 live 讀，改了 .env 不用重啟（決定紀錄 027）。
    """
    settings = live.current()
    store = ReminderStore(settings.data_dir / DB_FILE)

    def briefing_weather_now(now: datetime) -> str:
        current = live.current()
        key = current.cwa_api_key.get_secret_value() if current.cwa_api_key else None
        return briefing_weather(current.home_location, key, now)

    def fetch_agenda(start: datetime, end: datetime) -> list[AgendaItem]:
        service = gcal.calendar_service(settings.data_dir)
        return gcal.agenda(service, live.current().google_calendar_id, TimeRange(start, end))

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
                lambda: live.current().briefing_time,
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
                lambda: live.current().meeting_remind_minutes,
            ),
        ),
    ]
    tasks: list[asyncio.Task[None]] = []
    for kind, label, job in jobs:
        task = asyncio.create_task(job)
        task.add_done_callback(_watcher_stopped(kind, label, display))
        tasks.append(task)
    return tasks


def make_brain(settings: Settings, ask_permission: AskPermission) -> Brain:
    return ClaudeCodeBrain(
        cwd=settings.claude_workdir,
        ask_permission=ask_permission,
        permission_mode=settings.claude_permission_mode,
        config_dir=settings.claude_config_dir,
        memory_context=store_context(settings.data_dir / DB_FILE),
    )


async def run() -> None:
    settings = get_settings()
    live = LiveSettings(settings)
    log_path = setup_logging(settings.log_dir)
    conversation = Conversation()
    brain = make_brain(settings, conversation.ask_permission)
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
        tasks = start_schedulers(live, TERMINAL)
    else:
        # 桌面外殼已在背景跑排程，這裡只對話，避免同一個提醒送兩次
        log_event("schedulers_skipped", reason="locked")
        print("  [提醒、簡報等排程由背景的 JARVIS 負責，這個視窗只對話]")
    try:
        await chat(
            brain,
            conversation,
            lambda: live.current().idle_reset_minutes * 60,
            conversation_recorder(
                settings, lambda: live.current().conversation_keep_days, "terminal"
            ),
        )
    finally:
        for task in tasks:
            task.cancel()
        lock.release()
        await brain.close()
        log_event("stop")


def _permission_payload(request: PermissionRequest) -> dict[str, Any]:
    """權限詢問轉成給視窗顯示的欄位；AskUserQuestion 附上題目與選項。"""
    if request.tool_name == "AskUserQuestion":
        questions = [
            {
                "header": q.get("header", ""),
                "question": q.get("question", ""),
                "multiSelect": bool(q.get("multiSelect")),
                "options": [
                    {"label": o.get("label", ""), "description": o.get("description") or ""}
                    for o in q.get("options", [])
                ],
            }
            for q in request.input.get("questions", [])
        ]
        return {"form": "question", "questions": questions}
    return {
        "form": "permission",
        "title": request.title or request.tool_name,
        "description": request.description or "",
        "reason": request.reason or "",
        "detail": _summarize(request.input, 300),
    }


class DesktopChat:
    """桌面外殼模式的對話與權限確認（決定紀錄 026）。

    外殼從標準輸入送來 say／permission，回答與權限詢問以 JSON 事件輸出；
    Claude Code 啟動失敗或中途失效時只回報，下一句再重新啟動，不影響排程。
    設定頁的 settings_get／settings_set 由這裡直接讀寫 .env，不經過 Claude Code（決定紀錄 027）。
    """

    def __init__(
        self,
        display: JsonDisplay,
        idle_limit_s: float | Callable[[], float],
        live: LiveSettings | None = None,
        record: RecordTurn | None = None,
    ) -> None:
        self.display = display
        self.idle_limit_s = idle_limit_s
        self.live = live
        self.record = record
        self.brain: Brain | None = None
        self.turn: TurnRecord | None = None
        self._inbox: asyncio.Queue[str] = asyncio.Queue()
        self._pending: dict[str, tuple[PermissionRequest, asyncio.Future[PermissionDecision]]] = {}
        self._next_id = 0
        self._last_turn_end: float | None = None

    async def ask_permission(self, request: PermissionRequest) -> PermissionDecision:
        self._next_id += 1
        request_id = f"p{self._next_id}"
        future: asyncio.Future[PermissionDecision] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = (request, future)
        start = time.perf_counter()
        self.display.emit("permission_request", id=request_id, **_permission_payload(request))
        try:
            decision = await future
        finally:
            self._pending.pop(request_id, None)
        if self.turn is not None:
            self.turn.on_permission(request, decision, time.perf_counter() - start)
        return decision

    def deny_pending(self, message: str = "視窗已關閉，沒有人確認，已拒絕") -> None:
        for _, future in self._pending.values():
            if not future.done():
                future.set_result(PermissionDecision(allow=False, message=message))

    def handle_line(self, line: str) -> bool:
        """處理外殼送來的一行；收到 quit 回 False。要在事件迴圈的執行緒裡呼叫。"""
        stripped = line.strip()
        if not stripped:
            return True
        if stripped == "quit":
            return False
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError:
            data = None
        if not isinstance(data, dict):
            log_event("desktop_bad_command", line=stripped[:200])
            self.display.warn(f"看不懂外殼送來的指令：{stripped[:100]}")
            return True
        kind = data.get("type")
        if kind == "say":
            text = str(data.get("text", "")).strip()
            if text:
                self._inbox.put_nowait(text)
        elif kind == "permission":
            self._resolve(data)
        elif kind == "settings_get":
            self._send_settings()
        elif kind == "settings_set":
            self._save_settings(data.get("values"))
        else:
            log_event("desktop_bad_command", line=stripped[:200])
            self.display.warn(f"不認得的指令類型：{kind}")
        return True

    def _send_settings(self) -> None:
        if self.live is None:
            self.display.emit("settings_error", text="這個模式不能修改設定")
            return
        self.display.emit("settings", items=describe(self.live.current()))

    def _save_settings(self, values: object) -> None:
        if self.live is None:
            self.display.emit("settings_error", text="這個模式不能修改設定")
            return
        if not isinstance(values, dict):
            self.display.emit("settings_error", text="沒有收到要修改的設定")
            return
        changes = {str(k): str(v) for k, v in values.items()}
        try:
            result = update(changes, self.live.path)
        except (SettingError, OSError) as err:
            log_event("settings_update_failed", source="desktop", error=str(err))
            self.display.emit("settings_error", text=str(err))
            return
        self.display.emit(
            "settings_saved", changed=result["changed"], warning=result.get("warning")
        )
        self.display.emit("settings", items=describe(self.live.current()))

    def _resolve(self, data: dict[str, Any]) -> None:
        entry = self._pending.get(str(data.get("id")))
        if entry is None or entry[1].done():
            self.display.warn("這個確認已經回覆過或不存在")
            return
        request, future = entry
        answers = data.get("answers")
        if data.get("allow") is not True:
            decision = PermissionDecision(allow=False, message="使用者拒絕了這個動作")
        elif request.tool_name != "AskUserQuestion":
            decision = PermissionDecision(allow=True)
        elif isinstance(answers, dict):
            clean = {str(k): str(v) for k, v in answers.items()}  # pyright: ignore[reportUnknownVariableType]
            decision = PermissionDecision(
                allow=True, updated_input={**request.input, "answers": clean}
            )
        else:
            decision = PermissionDecision(allow=False, message="沒有收到回答")
        future.set_result(decision)

    async def read_commands(self, read_line: Callable[[], str]) -> None:
        """讀外殼的指令，直到收到 quit 或標準輸入關閉（外殼結束）。"""
        while True:
            line = await asyncio.to_thread(read_line)
            if not line or not self.handle_line(line):
                return

    async def _ensure_brain(self, factory: Callable[[AskPermission], Brain]) -> Brain | None:
        if self.brain is not None:
            return self.brain
        brain = factory(self.ask_permission)
        try:
            await brain.start()
        except BrainError as err:
            log_event("chat_failed", stage="start", error=str(err))
            self.display.emit("chat_error", text=f"Claude Code 無法啟動：{err}")
            await brain.close()
            return None
        self.brain = brain
        self.display.emit("chat_ready")
        return brain

    async def _drop_brain(self) -> None:
        brain, self.brain = self.brain, None
        if brain is not None:
            await brain.close()

    async def run(self, factory: Callable[[AskPermission], Brain]) -> None:
        """先啟動 Claude Code，之後一句一句處理外殼送來的話。"""
        await self._ensure_brain(factory)
        while True:
            text = await self._inbox.get()
            brain = await self._ensure_brain(factory)
            if brain is not None:
                await self._say(brain, text)

    async def _say(self, brain: Brain, text: str) -> None:
        idle_s = None if self._last_turn_end is None else time.monotonic() - self._last_turn_end
        limit = self.idle_limit_s() if callable(self.idle_limit_s) else self.idle_limit_s
        reason = reset_reason(text, idle_s, limit)
        turn: TurnRecord | None = None
        try:
            if reason is not None:
                await _reset(brain, reason)
                self.display.emit("reset", reason=reason)
            if reason == "user":
                self.display.emit("turn_done", is_error=False, error=None, timing="")
                return
            turn = self.turn = TurnRecord(text)
            # 等結果才知道 remember／forget 有沒有成功（forget 可能被拒絕）
            memory_calls: dict[str, str] = {}
            async for event in brain.ask(text):
                turn.on_event(event)
                if isinstance(event, TextDelta):
                    self.display.emit("text", text=event.text)
                elif isinstance(event, ToolUse):
                    self.display.emit("tool", name=event.name, detail=_summarize(event.input))
                    if event.name in (REMEMBER_TOOL, FORGET_TOOL) and event.id:
                        memory_calls[event.id] = event.name
                elif isinstance(event, ToolResult):
                    name = memory_calls.pop(event.tool_use_id, None)
                    notice = name and not event.is_error and memory_notice(name, event.content)
                    if notice:
                        self.display.emit("memory", **notice)
                elif isinstance(event, TurnDone):
                    fields = turn.fields(
                        is_error=event.is_error, claude_ms=event.duration_ms, answer=event.result
                    )
                    log_event("turn", source="desktop", **fields)
                    if self.record is not None and not event.is_error and event.result:
                        self.record(text, event.result, turn.tools)
                    self.display.emit(
                        "turn_done",
                        is_error=event.is_error,
                        error=event.result if event.is_error else None,
                        timing=_timing(fields),
                    )
        except BrainError as err:
            fields = turn.fields(is_error=True, claude_ms=None) if turn else {"text": text}
            log_event("turn_failed", source="desktop", **fields, error=str(err))
            self.display.emit("chat_error", text=f"Claude Code 中途失效：{err}，下一句會重新啟動")
            await self._drop_brain()
        finally:
            self.turn = None
            self._last_turn_end = time.monotonic()

    async def close(self) -> None:
        self.deny_pending()
        await self._drop_brain()


async def run_background() -> int:
    """桌面外殼啟動的背景模式（決定紀錄 025、026）：跑排程與對話，事件以 JSON 輸出到標準輸出。"""
    settings = get_settings()
    setup_logging(settings.log_dir)
    display = JsonDisplay()
    lock = SchedulerLock(settings.data_dir)
    if not lock.acquire():
        log_event("background_refused", reason="locked")
        display.emit("error", text="已經有另一個 JARVIS 在跑提醒與排程，背景模式不啟動")
        return 1
    log_event("start", mode="background")
    live = LiveSettings(settings)
    tasks = start_schedulers(live, display)
    display.emit("ready", pid=os.getpid())
    chat = DesktopChat(
        display,
        lambda: live.current().idle_reset_minutes * 60,
        live,
        conversation_recorder(settings, lambda: live.current().conversation_keep_days, "desktop"),
    )
    chat_task = asyncio.create_task(chat.run(lambda ask: make_brain(settings, ask)))
    chat_task.add_done_callback(_watcher_stopped("chat", "對話功能", display))
    try:
        await chat.read_commands(sys.stdin.readline)
    finally:
        # 先拒絕還在等的確認，Claude Code 才不會卡在等回覆
        chat.deny_pending()
        for task in [chat_task, *tasks]:
            task.cancel()
        await asyncio.gather(chat_task, return_exceptions=True)
        await chat.close()
        lock.release()
        log_event("stop", mode="background")
        display.emit("stopped")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="jarvis")
    parser.add_argument(
        "--background",
        action="store_true",
        help="給桌面外殼用：跑提醒、排程與對話，輸入輸出都是每行一筆 JSON",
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
