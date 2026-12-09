import asyncio
from pathlib import Path

import pytest
import yaml

import jarvis.tools.server as server_module
from jarvis.config import Settings
from jarvis.memory.skills import MAX_DESCRIPTION, SkillStore
from jarvis.tools.server import delete_skill, save_skill, server


def _frontmatter(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    _, header, _ = text.split("---\n", 2)
    return yaml.safe_load(header)


def test_save_writes_claude_code_skill(tmp_path: Path) -> None:
    store = SkillStore(tmp_path)
    saved = store.save(
        "organize-downloads", "使用者要整理下載資料夾時使用：照副檔名分類", "1. 圖片放 Pictures\n"
    )
    assert saved.path == tmp_path / "organize-downloads" / "SKILL.md"
    assert saved.previous is None
    # 描述含冒號、引號也要是合法的 frontmatter
    meta = _frontmatter(saved.path)
    assert meta == {
        "name": "organize-downloads",
        "description": "使用者要整理下載資料夾時使用：照副檔名分類",
    }
    assert saved.path.read_text(encoding="utf-8").endswith("1. 圖片放 Pictures\n")


def test_save_same_name_updates_and_returns_previous(tmp_path: Path) -> None:
    store = SkillStore(tmp_path)
    store.save("weekly-report", "寫週報時使用", "舊步驟")
    second = store.save("weekly-report", "寫週報時使用", "新步驟")
    assert second.previous is not None and "舊步驟" in second.previous
    assert "新步驟" in second.path.read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["Organize", "整理", "a_b", "-a", "a--b", "../x", "a" * 65, ""])
def test_save_rejects_bad_names(tmp_path: Path, name: str) -> None:
    with pytest.raises(ValueError, match="skill 名稱"):
        SkillStore(tmp_path).save(name, "描述", "步驟")
    assert list(tmp_path.iterdir()) == []


def test_save_rejects_empty_or_long_fields(tmp_path: Path) -> None:
    store = SkillStore(tmp_path)
    with pytest.raises(ValueError, match="description"):
        store.save("a", "  ", "步驟")
    with pytest.raises(ValueError, match="description"):
        store.save("a", "字" * (MAX_DESCRIPTION + 1), "步驟")
    with pytest.raises(ValueError, match="steps"):
        store.save("a", "描述", "\n ")


def test_delete_removes_skill(tmp_path: Path) -> None:
    store = SkillStore(tmp_path)
    store.save("weekly-report", "寫週報時使用", "步驟")
    content = store.delete("weekly-report")
    assert "步驟" in content
    assert not (tmp_path / "weekly-report").exists()
    with pytest.raises(FileNotFoundError):
        store.delete("weekly-report")


def test_delete_keeps_folders_with_other_files(tmp_path: Path) -> None:
    # 不是 save_skill 建的 skill（帶有其他檔案）不整個刪掉
    store = SkillStore(tmp_path)
    store.save("imported", "描述", "步驟")
    (tmp_path / "imported" / "script.py").write_text("print(1)", encoding="utf-8")
    with pytest.raises(ValueError, match="script.py"):
        store.delete("imported")
    assert (tmp_path / "imported" / "SKILL.md").is_file()


def test_skills_dir_follows_claude_config_dir(tmp_path: Path) -> None:
    settings = Settings(JARVIS_CLAUDE_CONFIG_DIR=tmp_path)  # type: ignore[call-arg]
    assert settings.claude_skills_dir == tmp_path / "skills"


def test_tools_save_and_delete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = SkillStore(tmp_path)
    monkeypatch.setattr(server_module, "_skill_store", lambda: store)
    created = save_skill("weekly-report", "寫週報時使用", "步驟")
    assert created["status"] == "created" and created["previous"] is None
    updated = save_skill("weekly-report", "寫週報時使用", "新步驟")
    assert updated["status"] == "updated" and "步驟" in updated["previous"]
    assert delete_skill("weekly-report")["status"] == "deleted"


def test_skill_tools_are_confirm() -> None:
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    for name in ("save_skill", "delete_skill"):
        assert tools[name].meta == {"jarvis/permission": "confirm"}
