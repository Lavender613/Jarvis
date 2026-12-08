"""擋 Claude Code 讀寫 `.env` 與 Google 登入憑證：PreToolUse hook（決定紀錄 016、023、027）。

金鑰只該由 JARVIS 自己的程式（`jarvis/config.py`）讀取，模型沒有理由看到。Google 的 token 與
OAuth 用戶端檔（`google_token.json`、`google_client_secret.json`）也一樣：token 有 Gmail 寄信
權限，模型讀到就能繞過工具自己寄信。Read、Grep 指到這些檔案，或 Bash、PowerShell 指令裡
出現這些檔名時，直接回 "deny"，不轉問使用者。Write、Edit 寫這些檔案也擋：設定要透過
`update_setting` 工具改（只開放白名單），直接改 `.env` 可能動到權限模式等安全設定。

和 delete_guard 一樣由 Claude Code 直接用檔案路徑執行，只能用標準函式庫。
用字面比對，做不到完整：萬用字元、寫成腳本再執行、Grep 搜整個資料夾都擋不到。
"""

import json
import re
import sys

GUARDED_TOOLS = ("Read", "Grep", "Bash", "PowerShell", "Write", "Edit")

# 和 .gitignore 一致：.env 與 .env.* 都是機密，只有 .env.example 不是
_ALLOWED_SUFFIXES = {"example"}
# 前後不能接檔名字元，避免誤判 os.environ、prod.env、.envrc 這類字
_ENV_NAME = re.compile(r"(?<![\w.-])\.env(?:\.([\w.-]+))?(?![\w-])", re.IGNORECASE)
# 檔名寫死在 jarvis/tools/google_auth.py；這裡只能用標準函式庫，不 import
_GOOGLE_NAME = re.compile(r"google_(?:token|client_secret)\.json", re.IGNORECASE)

REASON = (
    "這個檔案存放 API 金鑰或 Google 登入憑證（.env、google_token.json），JARVIS 不讓模型讀寫；"
    "要改 JARVIS 的設定請用 update_setting 工具，其他設定請使用者自己打開檔案修改"
)


def _mentions_secret(text: str) -> bool:
    if _GOOGLE_NAME.search(text):
        return True
    for match in _ENV_NAME.finditer(text):
        suffix = match.group(1)
        if suffix is None or suffix.lower().rstrip(".") not in _ALLOWED_SUFFIXES:
            return True
    return False


def check(tool_name: str, tool_input: dict[str, object]) -> bool:
    """要擋下時回傳 True。"""
    if tool_name not in GUARDED_TOOLS:
        return False
    if tool_name in ("Read", "Write", "Edit"):
        # 寫也擋：設定要透過 update_setting 改（決定紀錄 027），模型改 .env 可能動到權限模式
        fields = ("file_path",)
    elif tool_name == "Grep":
        fields = ("path", "glob")
    else:
        fields = ("command",)
    return any(
        isinstance(value, str) and _mentions_secret(value)
        for value in (tool_input.get(f) for f in fields)
    )


def _deny(reason: str) -> dict[str, object]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def decide(payload: dict[str, object]) -> dict[str, object] | None:
    """依 hook 輸入決定要不要擋下；None 代表不表示意見。"""
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    return _deny(REASON) if check(str(payload.get("tool_name", "")), tool_input) else None


def main() -> None:
    try:
        # Windows 上 stdin 預設是系統編碼（cp950），Claude Code 送的是 UTF-8
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        result = decide(payload)
    except Exception as err:
        # 判斷失敗時寧可擋下，不放行
        print(f"secret_guard 無法判斷：{err!r}", file=sys.stderr)
        result = _deny(f"JARVIS 金鑰把關無法判斷這個動作（{type(err).__name__}），已擋下")
    if result is not None:
        # 保持 ASCII 輸出，不受 Windows 主控台編碼影響
        print(json.dumps(result))


if __name__ == "__main__":
    main()
