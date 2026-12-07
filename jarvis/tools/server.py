"""JARVIS 自訂工具的 MCP server（決定紀錄 006）。

由常駐的 Claude Code 以 stdio 啟動（`python -m jarvis.tools.server`），
工具名稱在 Claude Code 內會變成 `mcp__jarvis__<工具名>`。
"""

import json
import os
import subprocess
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal, TypeVar

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from jarvis.config import get_settings
from jarvis.scheduler.reminders import DB_FILE, Reminder, ReminderStore

SERVER_NAME = "jarvis"

Permission = Literal["read", "reversible", "confirm"]

_F = TypeVar("_F", bound=Callable[..., Any])

server = MCPServer(SERVER_NAME)


def jarvis_tool(permission: Permission) -> Callable[[_F], _F]:
    """註冊工具並標註權限等級；等級同時轉成 MCP 的 annotations，讓 Claude Code 也看得到。"""
    annotations = ToolAnnotations(
        read_only_hint=permission == "read",
        destructive_hint=permission == "confirm",
    )
    return server.tool(annotations=annotations, meta={"jarvis/permission": permission})


@jarvis_tool("read")
def get_time() -> dict[str, str]:
    """取得使用者電腦目前的本機日期、時間、星期與時區。問到現在幾點、今天日期時使用。"""
    now = datetime.now().astimezone()
    return {
        "iso": now.isoformat(timespec="seconds"),
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M:%S"),
        "weekday": "一二三四五六日"[now.weekday()],
        "utc_offset": now.strftime("%z"),
        "timezone": now.tzname() or "",
    }


# 開始功能表上的程式（傳統程式與 UWP 都有），輸出成 JSON；強制 UTF-8 才不會把中文名稱弄成亂碼
_START_APPS_SCRIPT = (
    "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
    "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"
)
_START_APPS_TIMEOUT = 15


def _start_apps() -> list[dict[str, str]]:
    """讀開始功能表的程式清單（名稱與 AppID）。"""
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", _START_APPS_SCRIPT],
        capture_output=True,
        timeout=_START_APPS_TIMEOUT,
        check=False,
    )
    if proc.returncode != 0:
        error = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"讀取開始功能表失敗（exit code {proc.returncode}）：{error}")
    data = json.loads(proc.stdout.decode("utf-8-sig") or "[]")
    # 只有一個程式時 ConvertTo-Json 會輸出單一物件而不是陣列
    items = data if isinstance(data, list) else [data]
    return [{"name": item["Name"], "app_id": item["AppID"]} for item in items]


def _launch(app_id: str) -> None:
    # 傳統程式與 UWP 都能用 shell:AppsFolder\<AppID> 開啟
    os.startfile(f"shell:AppsFolder\\{app_id}")


def _normalize(name: str) -> str:
    return "".join(name.split()).casefold()


@jarvis_tool("reversible")
def open_app(name: str) -> dict[str, Any]:
    """開啟電腦上安裝的應用程式（從開始功能表找），例如記事本、小算盤、Chrome、LINE。

    name 用程式在開始功能表上的名稱或其中一段，例如「記事本」「Visual Studio Code」。
    找到多個時不會開啟，會回傳候選清單，請問使用者要開哪一個；找不到時回傳 not_found。
    """
    query = _normalize(name)
    if not query:
        return {"status": "not_found", "message": "沒有提供程式名稱"}
    apps = _start_apps()
    exact = [app for app in apps if _normalize(app["name"]) == query]
    matches = exact or [app for app in apps if query in _normalize(app["name"])]
    if not matches:
        return {"status": "not_found", "message": f"開始功能表上找不到「{name}」"}
    if len(matches) > 1:
        return {"status": "ambiguous", "candidates": [app["name"] for app in matches]}
    [app] = matches
    _launch(app["app_id"])
    return {"status": "opened", "name": app["name"]}


def _reminder_store() -> ReminderStore:
    # 資料夾由 JARVIS 啟動 Claude Code 時以 JARVIS_DATA_DIR 傳入絕對路徑（決定紀錄 010）
    return ReminderStore(get_settings().data_dir / DB_FILE)


def _reminder_info(reminder: Reminder) -> dict[str, Any]:
    return {
        "id": reminder.id,
        "message": reminder.message,
        "due": reminder.due_local.isoformat(timespec="minutes"),
    }


@jarvis_tool("reversible")
def set_reminder(
    message: str, after_minutes: float | None = None, at: str | None = None
) -> dict[str, Any]:
    """設定一次性的提醒，時間到了 JARVIS 會跳出通知。

    after_minutes 與 at 擇一：「25 分鐘後」用 after_minutes=25；指定時刻用 at，
    格式是本機時間的 ISO 8601，例如 "2026-12-08T09:00"。message 是到時要提醒的內容。
    """
    if (after_minutes is None) == (at is None):
        raise ValueError("after_minutes 與 at 要擇一提供")
    if not message.strip():
        raise ValueError("提醒內容不能是空的")
    now = time.time()
    if after_minutes is not None:
        if after_minutes <= 0:
            raise ValueError("after_minutes 必須大於 0")
        due = now + after_minutes * 60
    else:
        assert at is not None
        try:
            # 沒有時區的時間當成本機時間
            due = datetime.fromisoformat(at).astimezone().timestamp()
        except ValueError as err:
            raise ValueError(f"at 不是有效的 ISO 8601 時間：{at}") from err
        if due <= now:
            raise ValueError(f"{at} 已經過了，請給未來的時間")
    return _reminder_info(_reminder_store().add(message.strip(), due))


@jarvis_tool("read")
def list_reminders() -> dict[str, Any]:
    """列出還沒到期的提醒（含 id，取消時要用）。"""
    return {"reminders": [_reminder_info(r) for r in _reminder_store().pending()]}


@jarvis_tool("reversible")
def cancel_reminder(reminder_id: int) -> dict[str, Any]:
    """取消一個還沒到期的提醒；reminder_id 從 list_reminders 或 set_reminder 的結果取得。"""
    reminder = _reminder_store().cancel(reminder_id)
    if reminder is None:
        return {"status": "not_found", "message": f"沒有編號 {reminder_id} 的待提醒項目"}
    return {"status": "cancelled", **_reminder_info(reminder)}


if __name__ == "__main__":
    server.run("stdio")
