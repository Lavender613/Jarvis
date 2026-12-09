"""刪除把關：Claude Code 的 PreToolUse hook（決定紀錄 007）。

auto mode 下使用者指名的刪除會直接執行，不會詢問（決定紀錄 003）。這支腳本在每次 Bash、
PowerShell 指令與 Write 工具執行前被呼叫，看到刪除或覆蓋就回 "ask"，讓 Claude Code 把動作以
can_use_tool 送到 JARVIS 問使用者。Write 只在目標是既有檔案時詢問；Edit 只改一部分、不問
（決定紀錄 030）。

Claude Code 直接用檔案路徑執行這支腳本，不在 jarvis 套件環境內，只能用標準函式庫。
用字面比對，做不到完整：漏掉的寫法仍由 auto mode 的分類器判斷。
"""

import json
import re
import sys
from pathlib import Path

SHELL_TOOLS = ("Bash", "PowerShell")
GUARDED_TOOLS = (*SHELL_TOOLS, "Write")

# 短指令名（rm、del）只在指令開頭的位置才算，避免誤判 "format"、"-Confirm" 這類字
_COMMAND_START = (
    r"(?:^|[;&|({\n]|\bthen\b|\bdo\b|\bxargs\b|\bsudo\b|-exec\b|\bcmd(?:\.exe)?\s+/[ck]\b)\s*"
)
_SHORT_DELETE = re.compile(
    _COMMAND_START + r"(?:rm|rmdir|rd|del|erase|ri|unlink|shred)(?=\s|$)",
    re.IGNORECASE,
)

# 長名稱不會跟其他字混淆，出現在任何位置都算
_DELETE_PATTERNS = [
    (re.compile(r"\bRemove-Item\w*\b", re.IGNORECASE), "Remove-Item"),
    (re.compile(r"\bClear-Content\b", re.IGNORECASE), "Clear-Content"),
    (re.compile(r"\bClear-RecycleBin\b", re.IGNORECASE), "清空資源回收筒"),
    (re.compile(r"\bgit\s+rm\b(?![^;&|\n]*--cached)", re.IGNORECASE), "git rm"),
    (re.compile(r"\bgit\s+clean\b", re.IGNORECASE), "git clean"),
    (re.compile(r"\bfind\b[^;&|\n]*\s-delete\b"), "find -delete"),
    # .NET：[IO.File]::Delete、FileInfo.Delete()、VisualBasic 的 DeleteFile／DeleteDirectory
    (
        re.compile(r"(?:::|\.)Delete\s*\(|\bDelete(?:File|Directory)\b", re.IGNORECASE),
        ".NET Delete",
    ),
    (
        re.compile(r"\bos\.(?:remove|unlink|rmdir|removedirs)\b|\bshutil\.rmtree\b|\bsend2trash\b"),
        "Python 刪除",
    ),
    (re.compile(r"\.(?:unlink|rmdir)\s*\("), "Python 刪除"),
]

_OVERWRITE_PATTERNS = [
    (
        re.compile(
            r"\b(?:Move-Item|Copy-Item|move|copy|mi|cpi)\b[^;&|\n]*\s-Force\b", re.IGNORECASE
        ),
        "-Force 覆蓋",
    ),
    (
        re.compile(_COMMAND_START + r"(?:mv|cp)\s+(?:-\w*f\w*|--force)\b"),
        "mv／cp -f 覆蓋",
    ),
]

# 單一 > 的導向（不含 >>、2>&1、>&2、=>、->）；目標是既有檔案時才算覆蓋
_REDIRECT = re.compile(r"(?<![>&\d=-])(?:\d)?>(?![>&])\s*(\"[^\"]+\"|'[^']+'|[^\s;&|)]+)")
_NULL_TARGETS = {"$null", "/dev/null", "nul", "nul:"}

# Set-Content、Out-File 會整個覆寫目標檔案；範圍算到下一個 ; | 或換行
_CONTENT_WRITE = re.compile(r"\b(Set-Content|Out-File)\b([^;|\n]*)", re.IGNORECASE)
_TOKEN = re.compile(r"\"[^\"]*\"|'[^']*'|\S+")
_PATH_PARAMS = {"-path", "-literalpath", "-lp", "-pspath", "-filepath"}
# 後面要接一個值的參數；其餘以 - 開頭的當成開關
_VALUE_PARAMS = {
    "-value",
    "-encoding",
    "-width",
    "-stream",
    "-filter",
    "-include",
    "-exclude",
    "-credential",
    "-inputobject",
}
# 加在後面或不覆寫既有檔案，不算覆蓋
_SAFE_SWITCHES = {"-append", "-noclobber"}


def _overwritten_files(command: str, cwd: Path) -> list[str]:
    found = []
    for match in _REDIRECT.finditer(command):
        target = match.group(1).strip("\"'")
        if target.lower() in _NULL_TARGETS or target.startswith("$"):
            continue
        if _is_existing_file(target, cwd):
            found.append(target)
    return found


def _is_existing_file(target: str, cwd: Path) -> bool:
    path = Path(target)
    if not path.is_absolute():
        path = cwd / path
    try:
        return path.is_file()
    except OSError:
        # 路徑格式不合法（例如含萬用字元）時無法判斷，當成不是既有檔案
        return False


def _content_write_target(args: str) -> str | None:
    """找出 Set-Content／Out-File 的目標路徑；-Append 這類不覆寫的回傳 None。"""
    tokens = _TOKEN.findall(args)
    target = None
    i = 0
    while i < len(tokens):
        token = tokens[i]
        name = token.lower()
        if name.startswith("-") and ":" in name:
            # -Path:a.txt、-Append:$true 這種寫法
            name, _, value = token.partition(":")
            name = name.lower()
            if name in _PATH_PARAMS:
                target = value
            elif name in _SAFE_SWITCHES and value.lower() != "$false":
                return None
            i += 1
            continue
        if name in _SAFE_SWITCHES:
            return None
        if name in _PATH_PARAMS or name in _VALUE_PARAMS:
            if name in _PATH_PARAMS and i + 1 < len(tokens):
                target = tokens[i + 1]
            i += 2
            continue
        if not name.startswith("-") and target is None:
            # 第一個位置參數就是路徑（Set-Content 的 -Path、Out-File 的 -FilePath）
            target = token
        i += 1
    return target


def _content_overwrites(command: str, cwd: Path) -> tuple[list[str], list[str]]:
    """回傳（會被覆寫的既有檔案, 執行前看不出是哪個檔案的目標）。"""
    existing: list[str] = []
    unknown: list[str] = []
    for match in _CONTENT_WRITE.finditer(command):
        target = _content_write_target(match.group(2))
        if target is None:
            continue
        target = target.strip("\"'")
        # 變數、運算式、萬用字元在執行前看不出目標，寧可多問
        if target.startswith("$") or "(" in target or "*" in target or "?" in target:
            unknown.append(target)
        elif _is_existing_file(target, cwd):
            existing.append(target)
    return existing, unknown


def check_write(file_path: str, cwd: Path) -> str | None:
    """Write 工具：目標是既有檔案時回傳原因，新建檔案回傳 None。"""
    if file_path and _is_existing_file(file_path, cwd):
        return f"這個動作會整個覆寫既有檔案（{file_path}），JARVIS 要先問過使用者"
    return None


def check(tool_name: str, command: str, cwd: Path) -> str | None:
    """Bash、PowerShell 指令需要使用者確認時回傳原因，否則回傳 None。"""
    if tool_name not in SHELL_TOOLS:
        return None
    if _SHORT_DELETE.search(command):
        return "這個指令會刪除檔案，JARVIS 要先問過使用者"
    for pattern, label in _DELETE_PATTERNS:
        if pattern.search(command):
            return f"這個指令會刪除檔案（{label}），JARVIS 要先問過使用者"
    for pattern, label in _OVERWRITE_PATTERNS:
        if pattern.search(command):
            return f"這個指令可能覆蓋既有檔案（{label}），JARVIS 要先問過使用者"
    existing, unknown = _content_overwrites(command, cwd)
    files = _overwritten_files(command, cwd) + existing
    if files:
        return f"這個指令會覆寫既有檔案（{', '.join(files)}），JARVIS 要先問過使用者"
    if unknown:
        return (
            f"這個指令可能覆寫既有檔案（{', '.join(unknown)}，執行前看不出目標），"
            "JARVIS 要先問過使用者"
        )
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
    if not isinstance(tool_input, dict):
        return None
    tool_name = str(payload.get("tool_name", ""))
    cwd = Path(str(payload.get("cwd") or "."))
    if tool_name == "Write":
        file_path = tool_input.get("file_path")
        reason = check_write(file_path, cwd) if isinstance(file_path, str) else None
        return _ask(reason) if reason else None
    command = tool_input.get("command")
    if not isinstance(command, str):
        return None
    reason = check(tool_name, command, cwd)
    return _ask(reason) if reason else None


def main() -> None:
    try:
        # Windows 上 stdin 預設是系統編碼（cp950），Claude Code 送的是 UTF-8
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        result = decide(payload)
    except Exception as err:
        # 判斷失敗時寧可多問一次，不放行
        print(f"delete_guard 無法判斷：{err!r}", file=sys.stderr)
        result = _ask(f"JARVIS 刪除把關無法判斷這個指令（{type(err).__name__}），先問過使用者")
    if result is not None:
        # 保持 ASCII 輸出，不受 Windows 主控台編碼影響
        print(json.dumps(result))


if __name__ == "__main__":
    main()
