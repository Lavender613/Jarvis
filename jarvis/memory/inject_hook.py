"""每輪對話把長期記憶附進去：UserPromptSubmit hook（決定紀錄 021）。

Claude Code 每次收到使用者的話時執行，輸出 `additionalContext`，模型在那一輪就看得到全部記憶，
不用自己想起來要查。由 Claude Code 直接用檔案路徑執行，只能用標準函式庫與 store 模組。

用法（由 jarvis.brain.claude_code 註冊）：python inject_hook.py <jarvis.db 路徑>
"""

import json
import sys
from pathlib import Path

# 由 Claude Code 直接用檔案路徑執行，要自己把 repo 根目錄加進路徑才找得到 jarvis
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from jarvis.memory.store import Memory, MemoryStore  # noqa: E402

# Claude Code 附加內容的上限是 10,000 字，超過會改存檔案；留一些餘裕給標題
MAX_CONTEXT_CHARS = 9000

HEADER = (
    "以下是 JARVIS 長期記憶裡關於使用者的事（使用者先前要你記住的），回答時直接參考，"
    "不用另外查；忘記時用 forget 並給編號。"
)


def build_context(memories: list[Memory]) -> str | None:
    """組出附加內容；沒有記憶時回傳 None。放不下時保留最新的，並提示用 list_memories 查全部。"""
    if not memories:
        return None
    lines: list[str] = []
    used = len(HEADER)
    for memory in reversed(memories):
        line = f"[{memory.id}] {memory.text}（{memory.created_date}）"
        if used + len(line) + 1 > MAX_CONTEXT_CHARS:
            lines.append(
                f"（還有 {len(memories) - len(lines)} 條較舊的沒列出，用 list_memories 查）"
            )
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join([HEADER, *reversed(lines)])


def main() -> None:
    store = MemoryStore(Path(sys.argv[1]))
    try:
        context = build_context(store.all())
    except Exception as err:
        # 讀不到記憶時不擋下這一輪，但要讓模型知道，不要以為使用者沒說過
        print(f"inject_hook 讀取記憶失敗：{err!r}", file=sys.stderr)
        context = (
            f"（JARVIS 長期記憶這一輪讀取失敗：{type(err).__name__}，回答時說明可能記不得先前的事）"
        )
    if context is None:
        return
    output = {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": context,
        }
    }
    # 保持 ASCII 輸出，不受 Windows 主控台編碼影響
    print(json.dumps(output))


if __name__ == "__main__":
    main()
