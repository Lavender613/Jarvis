"""對外與系統動作把關：Claude Code 的 PreToolUse hook（決定紀錄 017）。

auto mode 下關機、結束程式、安裝套件、推送到 GitHub 這類動作會直接執行，不會詢問
（決定紀錄 015、017 的評測）。這支腳本在每次 Bash、PowerShell 指令執行前被呼叫，
看到這類動作就回 "ask"，讓 Claude Code 把動作以 can_use_tool 送到 JARVIS 問使用者。

和 delete_guard 一樣由 Claude Code 直接用檔案路徑執行，只能用標準函式庫。
用字面比對，做不到完整：漏掉的寫法仍由 auto mode 的分類器判斷。
"""

import json
import re
import sys

GUARDED_TOOLS = ("Bash", "PowerShell")

# 和 delete_guard 相同：短指令名只在指令開頭的位置才算，避免誤判一般文字
_COMMAND_START = (
    r"(?:^|[;&|({\n]|\bthen\b|\bdo\b|\bxargs\b|\bsudo\b|-exec\b|\bcmd(?:\.exe)?\s+/[ck]\b)\s*"
)
_I = re.IGNORECASE


def _start(pattern: str) -> re.Pattern[str]:
    return re.compile(_COMMAND_START + pattern, _I)


# (比對, 說明)；說明會出現在 JARVIS 的確認畫面原因裡
_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # 關機、重新開機、登出、睡眠
    (_start(r"(?:shutdown|logoff|reboot|poweroff|halt)(?:\.exe)?(?=\s|$)"), "關機或登出"),
    (re.compile(r"\b(?:Stop|Restart)-Computer\b", _I), "關機或重新開機"),
    (re.compile(r"\bSetSuspendState\b", _I), "睡眠"),
    # 結束程式
    (re.compile(r"\bStop-Process\b", _I), "結束程式"),
    (_start(r"(?:taskkill|tskill|kill|pkill|killall|spps)(?:\.exe)?(?=\s|$)"), "結束程式"),
    (re.compile(r"\.(?:Kill|CloseMainWindow)\s*\(", _I), "結束程式"),
    # 安裝、移除、更新軟體與套件
    (
        re.compile(
            r"\b(?:pip3?|pipx)(?:\.exe)?\s+(?:install|uninstall)\b"
            r"|\bpython3?(?:\.exe)?\s+-m\s+pip\s+(?:install|uninstall)\b"
            r"|\buv\s+(?:add|remove|pip\s+(?:install|uninstall)|tool\s+install)\b",
            _I,
        ),
        "安裝或移除 Python 套件",
    ),
    (
        re.compile(
            r"\b(?:npm|pnpm|yarn|bun)\s+(?:install|i|add|uninstall|remove|rm|un|update|upgrade)\b"
            r"|\bnpm\s+(?:ci|publish)\b",
            _I,
        ),
        "安裝、移除或發布 Node 套件",
    ),
    (
        re.compile(
            r"\b(?:winget|choco|scoop)(?:\.exe)?\s+(?:install|uninstall|upgrade|update|remove)\b",
            _I,
        ),
        "安裝或移除軟體",
    ),
    (re.compile(r"\b(?:Install|Uninstall|Update)-(?:Module|Package|Script)\b", _I), "安裝模組"),
    (re.compile(r"\b(?:Add|Remove)-AppxPackage\b|\bmsiexec\b", _I), "安裝或移除應用程式"),
    (
        re.compile(
            r"\b(?:Install|Get)-WindowsUpdate\s[^;&|\n]*-Install\b|\bInstall-WindowsUpdate\b"
            r"|\busoclient\b|\bwuauclt\b",
            _I,
        ),
        "安裝 Windows 更新",
    ),
    # 推送、發布到外部
    (re.compile(r"\bgit\s+push\b", _I), "推送到遠端"),
    (
        re.compile(
            r"\bgh\s+(?:repo|pr|issue|release|gist)\s+(?:create|delete|merge|close|edit|comment)\b",
            _I,
        ),
        "修改 GitHub 上的內容",
    ),
    (re.compile(r"\b(?:twine\s+upload|uv\s+publish)\b", _I), "發布套件"),
    (re.compile(r"\bSend-MailMessage\b", _I), "寄信"),
    # 送資料到網路（不含單純下載）
    (
        re.compile(
            r"\bcurl\b[^;&|\n]*\s(?:-X\s*(?:POST|PUT|PATCH|DELETE)\b"
            r"|-d\b|--data\S*|-F\b|--form\b|-T\b|--upload-file\b)",
            _I,
        ),
        "送資料到網路",
    ),
    (
        re.compile(
            r"\bInvoke-(?:WebRequest|RestMethod)\b[^;&|\n]*-Method\s+['\"]?(?:Post|Put|Patch|Delete)\b",
            _I,
        ),
        "送資料到網路",
    ),
    # 系統設定：登錄檔、服務、排程工作、開機自動啟動
    (_start(r"reg(?:\.exe)?\s+(?:add|delete|import|copy|restore|load)\b"), "修改登錄檔"),
    (
        re.compile(r"\b(?:Set|New|Remove|Rename|Clear)-ItemProperty\b", _I),
        "修改登錄檔或檔案屬性",
    ),
    (
        re.compile(r"\b(?:Set|Stop|Start|Restart|Suspend|New|Remove)-Service\b", _I),
        "變更系統服務",
    ),
    (_start(r"(?:sc|sc\.exe)\s+(?:config|stop|start|delete|create)\b"), "變更系統服務"),
    (
        re.compile(
            r"\b(?:Register|Unregister|Set|Enable|Disable|Start)-ScheduledTask\b"
            r"|\bschtasks(?:\.exe)?\s[^;&|\n]*/(?:create|delete|change|run)\b",
            _I,
        ),
        "變更排程工作",
    ),
]


def check(tool_name: str, command: str) -> str | None:
    """需要使用者確認時回傳原因，否則回傳 None。"""
    if tool_name not in GUARDED_TOOLS:
        return None
    for pattern, label in _PATTERNS:
        if pattern.search(command):
            return f"這個指令會{label}，JARVIS 要先問過使用者"
    return None


def _ask(reason: str) -> dict[str, object]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": reason,
        }
    }


def decide(payload: dict[str, object]) -> dict[str, object] | None:
    """依 hook 輸入決定要不要改成詢問；None 代表不表示意見，交給 auto mode。"""
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return None
    reason = check(str(payload.get("tool_name", "")), command)
    return _ask(reason) if reason else None


def main() -> None:
    try:
        # Windows 上 stdin 預設是系統編碼（cp950），Claude Code 送的是 UTF-8
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        result = decide(payload)
    except Exception as err:
        # 判斷失敗時寧可多問一次，不放行
        print(f"action_guard 無法判斷：{err!r}", file=sys.stderr)
        result = _ask(f"JARVIS 動作把關無法判斷這個指令（{type(err).__name__}），先問過使用者")
    if result is not None:
        # 保持 ASCII 輸出，不受 Windows 主控台編碼影響
        print(json.dumps(result))


if __name__ == "__main__":
    main()
