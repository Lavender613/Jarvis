"""判斷回答是否混進英文句子（決定紀錄 018）。

目前只用來記日誌與評測統計；語音階段再決定攔截方式。
"""

import re

# 連續五個以上英文單字就算混進英文；產品名（Microsoft Teams）、短指令（pip install a b）通常不到五個
_ENGLISH_RUN = re.compile(r"[A-Za-z']+(?:[ ,;:.]+[A-Za-z']+){4,}")
# 程式碼區塊、`指令`、引號內的原文（錯誤訊息、標題）不算
_QUOTED = re.compile(r"```.*?```|`[^`\n]*`|「[^」]*」|“[^”]*”|\"[^\"\n]*\"", re.DOTALL)
_CJK = re.compile(r"[一-鿿]")
_LATIN = re.compile(r"[A-Za-z]")


def has_english(answer: str) -> bool:
    """回答是否有英文句子；程式碼與引號內的文字不算。"""
    return _ENGLISH_RUN.search(_QUOTED.sub(" ", answer)) is not None


def is_english(text: str) -> bool:
    """使用者這句話是否用英文說；人設規定中英夾雜以中文回答，所以有任何中文字就不算。"""
    return _LATIN.search(text) is not None and _CJK.search(text) is None


def mixed_english(question: str, answer: str) -> bool:
    """使用者用中文問、回答卻混進英文句子。使用者用英文問時本來就該用英文回答，不算。"""
    return not is_english(question) and has_english(answer)
