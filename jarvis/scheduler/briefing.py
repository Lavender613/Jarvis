"""簡易早安簡報（決定紀錄 012）：主程式自己組內容，不經過 Claude。

目前內容：日期、星期、今天還沒到的提醒。天氣等 009 的工具做好再加。
"""

from collections.abc import Sequence
from datetime import datetime

from jarvis.scheduler.reminders import Reminder

JOB_NAME = "morning_briefing"
_WEEKDAY_NAMES = "一二三四五六日"


def compose_briefing(now: datetime, reminders: Sequence[Reminder]) -> str:
    """組出簡報文字；reminders 傳所有待送的提醒，這裡只挑今天、還沒到的。"""
    lines = [f"早安。今天是 {now.month} 月 {now.day} 日，星期{_WEEKDAY_NAMES[now.weekday()]}。"]
    today = [r for r in reminders if r.due >= now.timestamp() and r.due_local.date() == now.date()]
    if today:
        lines.append(f"今天有 {len(today)} 個提醒：")
        lines += [f"{r.due_local:%H:%M} {r.message}" for r in today]
    else:
        lines.append("今天沒有提醒。")
    return "\n".join(lines)
