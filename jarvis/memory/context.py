"""每輪對話把長期記憶附在使用者的話前面（決定紀錄 021）。

模型在那一輪就看得到全部記憶，不用自己想起來要查。曾用 Claude Code 的 UserPromptSubmit hook
附加，但有記憶時回答開頭常混進判斷過程或怪字（6 題各 2 輪 10／12），改成直接放進使用者訊息後 0／12。
"""

from collections.abc import Callable
from pathlib import Path

from jarvis.log import log_event
from jarvis.memory.store import Memory, MemoryStore

# 記憶全部帶入時的長度上限；超過時保留最新的
MAX_CONTEXT_CHARS = 9000
# 用到上限的這個比例就提醒使用者整理
NEAR_FULL_RATIO = 0.8

HEADER = (
    "以下是 JARVIS 長期記憶裡關於使用者的事（使用者先前要你記住的），回答時直接參考，"
    "不用另外查；忘記時用 forget 並給編號。"
)

MemoryContext = Callable[[], str | None]


def _line(memory: Memory) -> str:
    return f"[{memory.id}] {memory.text}（{memory.created_date}）"


def _fitting(memories: list[Memory]) -> list[str]:
    """從最新的往回放，放得下的記憶行（新的在前）。"""
    lines: list[str] = []
    used = len(HEADER)
    for memory in reversed(memories):
        line = _line(memory)
        if used + len(line) + 1 > MAX_CONTEXT_CHARS:
            break
        lines.append(line)
        used += len(line) + 1
    return lines


def build_context(memories: list[Memory]) -> str | None:
    """組出附加內容；沒有記憶時回傳 None。放不下時保留最新的，並提示用 list_memories 查全部。"""
    if not memories:
        return None
    lines = _fitting(memories)
    if len(lines) < len(memories):
        lines.append(f"（還有 {len(memories) - len(lines)} 條較舊的沒列出，用 list_memories 查）")
    return "\n".join([HEADER, *reversed(lines)])


def capacity_note(memories: list[Memory]) -> str | None:
    """記憶快滿或已經放不下時，給使用者看的提醒；還有空間時回傳 None。

    超過上限時較舊的記憶不會自動帶入，模型可能就照不到那些偏好，所以要讓使用者知道、自己整理，
    不要默默丟掉（決定紀錄 032）。
    """
    omitted = len(memories) - len(_fitting(memories))
    if omitted:
        return (
            f"長期記憶超過每輪帶入的上限，最舊的 {omitted} 條不會自動帶入；"
            "可以請 JARVIS 合併相近的記憶，或忘記用不到的。"
        )
    used = len(HEADER) + sum(len(_line(m)) + 1 for m in memories)
    if used >= MAX_CONTEXT_CHARS * NEAR_FULL_RATIO:
        return (
            f"長期記憶快滿了（約 {used * 100 // MAX_CONTEXT_CHARS}%），"
            "超過後最舊的記憶不會自動帶入；可以先合併或忘記用不到的。"
        )
    return None


def store_context(db_path: Path) -> MemoryContext:
    """給大腦用的記憶來源：每次呼叫都重讀資料庫，MCP server 剛寫入的下一輪就看得到。"""
    store = MemoryStore(db_path)

    def read() -> str | None:
        try:
            return build_context(store.all())
        except Exception as err:
            # 讀不到記憶時不擋下這一輪，但要讓模型知道，不要以為使用者沒說過
            log_event("memory_read_failed", error=repr(err))
            return (
                f"（JARVIS 長期記憶這一輪讀取失敗：{type(err).__name__}，"
                "回答時說明可能記不得先前的事）"
            )

    return read


UPDATED_NOTE = "（長期記憶有變動，以這份為準；先前列出、這裡沒有的已被忘記，不要再使用。）"
EMPTY_NOTE = "（JARVIS 長期記憶目前是空的；先前列出的都已被忘記，不要再使用。）"


def with_memory(context: str | None, text: str, updated: bool = False) -> str:
    """把記憶放在使用者的話前面。

    同一段對話只在第一句與記憶變動時附上（決定紀錄 021），之前附過的仍留在對話紀錄裡，
    所以變動時要說清楚以新的為準；記憶全被忘記時也要告知，不然模型會沿用舊的那份。
    """
    if context is None:
        return f"{EMPTY_NOTE}\n\n使用者說：{text}" if updated else text
    if updated:
        context = f"{UPDATED_NOTE}\n{context}"
    return f"{context}\n\n使用者說：{text}"
