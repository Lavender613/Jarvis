"""JARVIS 自己記下的做法（skill，決定紀錄 031）。

存成 Claude Code 的 skill：`<Claude Code 設定資料夾>/skills/<名稱>/SKILL.md`，
由 MCP 工具 `save_skill`、`delete_skill` 寫入與刪除，Claude Code 載入後用內建的 Skill 工具讀取。
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

# Claude Code 的 skill 名稱規則：小寫英文、數字、連字號，最長 64 字
_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_NAME = 64
# 描述會放進每一輪送出的內容，要短
MAX_DESCRIPTION = 200
MAX_STEPS = 4000
SKILL_FILE = "SKILL.md"


@dataclass(frozen=True)
class SavedSkill:
    name: str
    path: Path
    # 存檔前的完整內容；新建時為 None，要「改回來」時用
    previous: str | None


def _check_name(name: str) -> None:
    if len(name) > MAX_NAME or not _NAME_RE.match(name):
        raise ValueError(
            f"skill 名稱只能用小寫英文、數字與連字號，最長 {MAX_NAME} 字，例如 organize-downloads"
        )


def render(name: str, description: str, steps: str) -> str:
    # 描述用 JSON 字串寫進 frontmatter：JSON 字串也是合法的 YAML，冒號、引號不會弄壞格式
    return (
        f"---\nname: {name}\ndescription: {json.dumps(description, ensure_ascii=False)}\n---\n\n"
        f"{steps}\n"
    )


class SkillStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def save(self, name: str, description: str, steps: str) -> SavedSkill:
        _check_name(name)
        description = " ".join(description.split())
        if not description:
            raise ValueError("description 不能是空的，要寫什麼時候用這個做法")
        if len(description) > MAX_DESCRIPTION:
            raise ValueError(f"description 最多 {MAX_DESCRIPTION} 字")
        steps = steps.strip()
        if not steps:
            raise ValueError("steps 不能是空的")
        if len(steps) > MAX_STEPS:
            raise ValueError(f"steps 最多 {MAX_STEPS} 字，請精簡")
        path = self.root / name / SKILL_FILE
        previous = path.read_text(encoding="utf-8") if path.is_file() else None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render(name, description, steps), encoding="utf-8")
        return SavedSkill(name, path, previous)

    def delete(self, name: str) -> str:
        """刪掉一個 skill，回傳刪除前的內容。"""
        _check_name(name)
        folder = self.root / name
        path = folder / SKILL_FILE
        if not path.is_file():
            raise FileNotFoundError(f"找不到名為 {name} 的 skill")
        others = [p.name for p in folder.iterdir() if p.name != SKILL_FILE]
        if others:
            # 不是 save_skill 建的（裡面還有其他檔案），不替使用者整個資料夾刪掉
            raise ValueError(
                f"{name} 資料夾裡還有其他檔案（{', '.join(others)}），請使用者自己處理"
            )
        content = path.read_text(encoding="utf-8")
        path.unlink()
        folder.rmdir()
        return content
