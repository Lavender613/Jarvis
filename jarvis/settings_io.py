"""讓使用者改 JARVIS 自己的設定（決定紀錄 027）：設定頁與 `update_setting` 工具共用。

設定一律寫回 repo 根目錄的 `.env`，只改白名單裡的鍵，其他行與註解原樣保留。
主程式用 `LiveSettings` 在 `.env` 修改時間變了時重新讀取，排程不用重啟就套用新值。
"""

import os
import re
import threading
from dataclasses import dataclass
from datetime import time
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from jarvis.config import REPO_ENV_FILE, Settings
from jarvis.log import log_event
from jarvis.tools.weather import match_county


class SettingError(ValueError):
    """設定值不合格或不能改；訊息可以直接給使用者看。"""


@dataclass(frozen=True)
class Editable:
    key: str  # .env 的鍵
    field: str  # Settings 的欄位
    label: str
    hint: str  # 格式錯誤時給使用者的提示
    secret: bool = False


# 權限模式、Claude Code 設定資料夾、資料與日誌資料夾刻意不放：改錯會讓安全閘道失效或資料「消失」
EDITABLE: tuple[Editable, ...] = (
    Editable("JARVIS_BRIEFING_TIME", "briefing_time", "早安簡報時間", "請用 HH:MM，例如 09:00"),
    Editable("JARVIS_HOME_LOCATION", "home_location", "預設縣市", "請填台灣的縣市，例如 臺北市"),
    Editable(
        "JARVIS_MEETING_REMIND_MINUTES",
        "meeting_remind_minutes",
        "行程前幾分鐘提醒",
        "請填大於 0 的分鐘數",
    ),
    Editable(
        "JARVIS_IDLE_RESET_MINUTES",
        "idle_reset_minutes",
        "閒置幾分鐘後清空對話",
        "請填大於 0 的分鐘數",
    ),
    Editable(
        "JARVIS_CONVERSATION_KEEP_DAYS",
        "conversation_keep_days",
        "對話紀錄保留幾天",
        "請填大於 0 的天數",
    ),
    Editable(
        "JARVIS_CWA_API_KEY",
        "cwa_api_key",
        "中央氣象署授權碼",
        "授權碼只能是英數字與連字號",
        secret=True,
    ),
)
BY_KEY = {item.key: item for item in EDITABLE}

# 不用加引號的值；含空白、#、引號等就用單引號包起來（python-dotenv 單引號內不做跳脫）
_PLAIN_VALUE = re.compile(r"[^\s#'\"\\]*")


def _shown(value: Any) -> str:
    if isinstance(value, time):
        return f"{value:%H:%M}"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def describe(settings: Settings) -> list[dict[str, Any]]:
    """給設定頁顯示的目前值；金鑰只說有沒有設定，不送出值。"""
    result: list[dict[str, Any]] = []
    for item in EDITABLE:
        value = getattr(settings, item.field)
        entry: dict[str, Any] = {"key": item.key, "label": item.label, "secret": item.secret}
        if item.secret:
            entry["is_set"] = value is not None
        else:
            entry["value"] = _shown(value)
        result.append(entry)
    return result


def normalize(key: str, raw: str) -> str | None:
    """驗證一個新值並轉成要寫進 .env 的文字；空字串回傳 None，代表拿掉、改回預設值。"""
    item = BY_KEY.get(key)
    if item is None:
        raise SettingError(f"{key} 不能從這裡修改")
    text = raw.strip()
    if not text:
        return None
    if "\n" in text or "\r" in text:
        raise SettingError(f"{item.label}不能換行")
    if item.field == "home_location":
        matches = match_county(text)
        if len(matches) != 1:
            choices = f"，可能是：{'、'.join(matches)}" if matches else ""
            raise SettingError(f"{item.label}「{text}」對不到唯一的縣市{choices}")
        text = matches[0]
    if item.field == "briefing_time" and re.fullmatch(r"\d:\d\d", text):
        # pydantic 的時間格式要兩位數小時，「9:00」補成「09:00」
        text = "0" + text
    if item.secret and not re.fullmatch(r"[\w-]+", text):
        raise SettingError(f"{item.label}格式不對：{item.hint}")
    try:
        # 不讀 .env，只驗證這一個值
        parsed = Settings(_env_file=None, **{key: text})  # pyright: ignore[reportCallIssue]
    except ValidationError as err:
        raise SettingError(f"{item.label}「{text}」格式不對：{item.hint}") from err
    return text if item.secret else _shown(getattr(parsed, item.field))


def _quote(value: str) -> str:
    if _PLAIN_VALUE.fullmatch(value):
        return value
    if "'" in value:
        raise SettingError(f"設定值不能同時含有空白或 # 與單引號：{value}")
    return f"'{value}'"


def _assigns(line: str, key: str) -> bool:
    return re.match(rf"\s*(?:export\s+)?{re.escape(key)}\s*=", line) is not None


def _commented(line: str, key: str) -> bool:
    return re.match(rf"\s*#\s*{re.escape(key)}\s*=", line) is not None


def write_env(path: Path, changes: dict[str, str | None]) -> None:
    """把 changes 寫進 .env：值是 None 時改成註解（回到預設值）。

    已有的設定行就地取代；沒有時接在範本的註解行（`# KEY=`）後面，再沒有就加在最後。
    先寫暫存檔再取代，寫到一半失敗不會弄壞原本的 .env。
    """
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True) if path.exists() else []
    for key, value in changes.items():
        new_line = f"{key}={_quote(value)}\n" if value is not None else f"# {key}=\n"
        active = [i for i, line in enumerate(lines) if _assigns(line, key)]
        if active:
            # python-dotenv 以最後一行為準；只留一行，避免之後改了沒生效
            lines[active[0]] = new_line
            for i in reversed(active[1:]):
                del lines[i]
            continue
        if value is None:
            continue
        hint = next((i for i, line in enumerate(lines) if _commented(line, key)), None)
        if hint is not None:
            lines.insert(hint + 1, new_line)
            continue
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines.append(new_line)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("".join(lines), encoding="utf-8", newline="")
    os.replace(tmp, path)


def load(path: Path = REPO_ENV_FILE) -> Settings:
    return Settings(_env_file=path)  # pyright: ignore[reportCallIssue]


def _public(settings: Settings, item: Editable) -> str:
    value = getattr(settings, item.field)
    if item.secret:
        return "已設定" if value is not None else "未設定"
    return _shown(value)


def update(changes: dict[str, str], path: Path = REPO_ENV_FILE) -> dict[str, Any]:
    """驗證並寫入多個設定，回傳每個鍵修改前後的值（金鑰只回「已設定／未設定」）。

    任何一個值不合格就整批不寫，丟出 SettingError。
    """
    if not changes:
        raise SettingError("沒有要修改的設定")
    normalized = {key: normalize(key, raw) for key, raw in changes.items()}
    before = load(path)
    write_env(path, normalized)
    after = load(path)
    result: dict[str, Any] = {
        "changed": [
            {
                "key": key,
                "label": BY_KEY[key].label,
                "old": _public(before, BY_KEY[key]),
                "new": _public(after, BY_KEY[key]),
            }
            for key in normalized
        ]
    }
    # 環境變數優先於 .env，改了檔案也不會生效
    shadowed = [key for key in normalized if key in os.environ]
    if shadowed:
        result["warning"] = f"{'、'.join(shadowed)} 有設定環境變數，會蓋過 .env，改了不會生效"
    log_event("settings_updated", keys=list(normalized))
    return result


def _mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except FileNotFoundError:
        return None


class LiveSettings:
    """主程式用：`.env` 修改時間變了就重新讀，讓排程與對話不用重啟就套用新設定。

    只有讀取時才檢查（排程每 5 秒會讀一次），不另外跑監看。新的 .env 讀不出來時保留舊設定。
    資料夾、權限模式這類啟動時就用掉的設定，重新讀了也要重啟才會生效。
    """

    def __init__(self, initial: Settings, path: Path = REPO_ENV_FILE) -> None:
        self._settings = initial
        self.path = path
        self._mtime = _mtime(path)
        # 排程在不同執行緒讀設定
        self._lock = threading.Lock()

    def current(self) -> Settings:
        with self._lock:
            mtime = _mtime(self.path)
            if mtime == self._mtime:
                return self._settings
            self._mtime = mtime
            try:
                fresh = load(self.path)
            except ValidationError as err:
                log_event("settings_reload_failed", error=str(err))
                return self._settings
            changed = [
                item.key
                for item in EDITABLE
                if getattr(fresh, item.field) != getattr(self._settings, item.field)
            ]
            self._settings = fresh
            # 只記鍵名，金鑰的值不進日誌
            log_event("settings_reloaded", changed=changed)
            return fresh
