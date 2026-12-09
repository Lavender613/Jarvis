"""刪除把關：Claude Code 的 PreToolUse hook（決定紀錄 007）。

auto mode 下使用者指名的刪除會直接執行，不會詢問（決定紀錄 003）。這支腳本在每次 Bash、
PowerShell 指令與 Write 工具執行前被呼叫，看到刪除或覆蓋就回 "ask"，讓 Claude Code 把動作以
can_use_tool 送到 JARVIS 問使用者。Write 只在目標是既有檔案時詢問；Edit 只改一部分、不問
（決定紀錄 030）。

Claude Code 直接用檔案路徑執行這支腳本，不在 jarvis 套件環境內，只能用標準函式庫。
用字面比對，做不到完整：漏掉的寫法仍由 auto mode 的分類器判斷。
"""

import glob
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

# Set-Content、Out-File、Tee-Object 會整個覆寫目標檔案；範圍算到下一個 ; | 或換行
_CONTENT_WRITE = re.compile(r"\b(Set-Content|Out-File|Tee-Object)\b([^;|\n]*)", re.IGNORECASE)
# PowerShell 5.1 的別名：sc 是 Set-Content、tee 是 Tee-Object（Bash 的 sc 是服務管理，不算）
_CONTENT_WRITE_ALIAS = re.compile(_COMMAND_START + r"(sc|tee)(?=\s)([^;|\n]*)", re.IGNORECASE)
# Bash 的 tee 沒加 -a 會覆寫每個目標檔案
_BASH_TEE = re.compile(_COMMAND_START + r"tee(?=\s)([^;&|\n]*)")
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
    "-variable",
    "-tosession",
    "-fromsession",
}
# 加在後面或不覆寫既有檔案，不算覆蓋
_SAFE_SWITCHES = {"-append", "-noclobber"}

# 沒加 -Force／-f 也會覆蓋既有檔案的複製、移動。PowerShell 的 Move-Item 碰到既有檔案會報錯、
# 不會覆寫，所以只算 Copy-Item 與它的別名；Bash（Git Bash）的 mv、cp 都會直接覆寫
_PS_COPY = re.compile(
    r"(?:\bCopy-Item\b|" + _COMMAND_START + r"(?:copy|cp|cpi)(?=\s))([^;|\n]*)", re.IGNORECASE
)
_BASH_COPY_MOVE = re.compile(_COMMAND_START + r"(?:mv|cp)(?=\s)([^;&|\n]*)")
# 不覆蓋既有檔案（-n）或會逐一詢問（-i）
_BASH_NO_CLOBBER = {"-n", "--no-clobber", "-i", "--interactive", "--update=none"}
_WILDCARD = re.compile(r"[*?\[]")


def _overwritten_files(command: str, cwd: Path) -> list[str]:
    found = []
    for match in _REDIRECT.finditer(command):
        target = match.group(1).strip("\"'")
        if target.lower() in _NULL_TARGETS or target.startswith("$"):
            continue
        if _is_existing_file(target, cwd):
            found.append(target)
    return found


def _resolve(target: str, cwd: Path) -> Path:
    target = target.strip("\"'")
    # Git Bash 的 /c/Users/... 寫法換成 C:/Users/...
    drive = re.match(r"^/([a-zA-Z])(/|$)", target)
    if drive and sys.platform == "win32":
        target = f"{drive.group(1).upper()}:/{target[3:]}"
    path = Path(target).expanduser()
    return path if path.is_absolute() else cwd / path


def _is_existing_file(target: str, cwd: Path) -> bool:
    try:
        return _resolve(target, cwd).is_file()
    except (OSError, RuntimeError):
        # 路徑格式不合法（例如含萬用字元）時無法判斷，當成不是既有檔案
        return False


def _is_unknown_target(target: str) -> bool:
    """變數、運算式、萬用字元在執行前看不出目標。"""
    return (
        target.startswith("$") or "(" in target or "`" in target or bool(_WILDCARD.search(target))
    )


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


def _sort_target(target: str, cwd: Path, existing: list[str], unknown: list[str]) -> None:
    """依目標放進「既有檔案」或「看不出目標」；新檔案兩邊都不放。"""
    target = target.strip("\"'")
    if target.lower() in _NULL_TARGETS:
        return
    # 看不出目標的寧可多問
    if _is_unknown_target(target):
        unknown.append(target)
    elif _is_existing_file(target, cwd):
        existing.append(target)


def _content_overwrites(
    tool_name: str, command: str, cwd: Path, existing: list[str], unknown: list[str]
) -> None:
    """Set-Content、Out-File、Tee-Object（PowerShell 另含 sc、tee 別名）與 Bash 的 tee。"""
    if tool_name == "PowerShell":
        args = [m.group(2) for m in _CONTENT_WRITE.finditer(command)]
        args += [m.group(2) for m in _CONTENT_WRITE_ALIAS.finditer(command)]
        for arg in args:
            target = _content_write_target(arg)
            if target is not None:
                _sort_target(target, cwd, existing, unknown)
        return
    for match in _BASH_TEE.finditer(command):
        tokens = _TOKEN.findall(match.group(1))
        if any(t == "--append" or re.fullmatch(r"-[a-zA-Z]*a[a-zA-Z]*", t) for t in tokens):
            continue
        for token in tokens:
            if not token.startswith("-"):
                _sort_target(token, cwd, existing, unknown)


def _copy_into(
    sources: list[str], dest: str, cwd: Path, existing: list[str], unknown: list[str]
) -> None:
    """複製或移動 sources 到 dest：目標檔案已存在就算覆蓋。"""
    dest = dest.strip("\"'")
    if _is_unknown_target(dest):
        unknown.append(dest)
        return
    try:
        dest_path = _resolve(dest, cwd)
        is_dir = dest_path.is_dir() or dest.endswith(("/", "\\"))
    except (OSError, RuntimeError):
        return
    if not is_dir:
        if len(sources) == 1:
            _sort_target(dest, cwd, existing, unknown)
        return
    for source in sources:
        source = source.strip("\"'")
        if source.startswith("$") or "(" in source or "`" in source:
            unknown.append(source)
            continue
        if _WILDCARD.search(source):
            # 萬用字元在這裡展開，看資料夾裡有沒有同名檔案
            names = [Path(p).name for p in glob.glob(str(_resolve(source, cwd)))]
        else:
            names = [Path(source).name]
        for name in names:
            if name and (dest_path / name).is_file():
                existing.append(str(Path(dest) / name))


def _ps_copy_args(args: str) -> tuple[list[str], str | None]:
    """Copy-Item 的（來源, 目的地）：第一個位置參數是 -Path、第二個是 -Destination。"""
    tokens = _TOKEN.findall(args)
    sources: list[str] = []
    dest = None
    positional: list[str] = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        name, colon, value = token.partition(":") if token.startswith("-") else (token, "", "")
        name = name.lower()
        if name.startswith("-"):
            if not colon and (
                name in _PATH_PARAMS or name in _VALUE_PARAMS or name == "-destination"
            ):
                value = tokens[i + 1] if i + 1 < len(tokens) else ""
                i += 1
            if name in _PATH_PARAMS:
                sources += value.split(",")
            elif name == "-destination":
                dest = value
        else:
            positional.append(token)
        i += 1
    if not sources and positional:
        sources = positional.pop(0).split(",")
    if dest is None and positional:
        dest = positional[0]
    return [s for s in sources if s], dest


def _bash_copy_args(args: str) -> tuple[list[str], str | None]:
    """mv、cp 的（來源, 目的地）；-n、-i 這類不會直接覆蓋的回傳空來源。"""
    tokens = _TOKEN.findall(args)
    paths: list[str] = []
    dest = None
    options_done = False
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if options_done or not token.startswith("-") or token == "-":
            paths.append(token)
        elif token == "--":
            options_done = True
        elif token in _BASH_NO_CLOBBER or re.fullmatch(r"-[a-zA-Z]*[ni][a-zA-Z]*", token):
            return [], None
        elif token.startswith("--target-directory="):
            dest = token.partition("=")[2]
        elif token in ("-t", "-S"):
            if token == "-t" and i + 1 < len(tokens):
                dest = tokens[i + 1]
            i += 1
        i += 1
    if dest is not None:
        return paths, dest
    if len(paths) < 2:
        return [], None
    return paths[:-1], paths[-1]


def _copy_overwrites(
    tool_name: str, command: str, cwd: Path, existing: list[str], unknown: list[str]
) -> None:
    """沒加 -Force／-f 的複製、移動蓋到既有檔案。"""
    if tool_name == "PowerShell":
        parsed = [_ps_copy_args(m.group(1)) for m in _PS_COPY.finditer(command)]
    else:
        parsed = [_bash_copy_args(m.group(1)) for m in _BASH_COPY_MOVE.finditer(command)]
    for sources, dest in parsed:
        if sources and dest:
            _copy_into(sources, dest, cwd, existing, unknown)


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
    existing: list[str] = []
    unknown: list[str] = []
    _content_overwrites(tool_name, command, cwd, existing, unknown)
    _copy_overwrites(tool_name, command, cwd, existing, unknown)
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
