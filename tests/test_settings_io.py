"""設定頁與 update_setting 共用的設定讀寫（決定紀錄 027）。"""

import asyncio
import io
import json
import os
from datetime import time
from pathlib import Path
from typing import Any

import pytest

import jarvis.tools.server as server_module
from jarvis import settings_io
from jarvis.__main__ import DesktopChat
from jarvis.safety import secret_guard
from jarvis.settings_io import (
    EDITABLE,
    LiveSettings,
    SettingError,
    describe,
    load,
    normalize,
    update,
    write_env,
)
from jarvis.ui.display import JsonDisplay

TEMPLATE = """# 複製成 .env 後填入。
ANTHROPIC_API_KEY=

# 早安簡報時間，週一到週五送出（HH:MM，留空用 08:00）
# JARVIS_BRIEFING_TIME=

JARVIS_CWA_API_KEY=CWA-OLD-KEY
JARVIS_CLAUDE_PERMISSION_MODE=auto
"""


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # 環境變數會蓋過 .env，測試前清掉，結果才不受個人設定影響
    for key in [item.key for item in EDITABLE] + ["JARVIS_CLAUDE_PERMISSION_MODE"]:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def env_file(tmp_path: Path) -> Path:
    path = tmp_path / ".env"
    path.write_text(TEMPLATE, encoding="utf-8")
    return path


def test_write_env_inserts_after_template_comment_and_keeps_others(env_file: Path) -> None:
    write_env(env_file, {"JARVIS_BRIEFING_TIME": "09:00"})
    lines = env_file.read_text(encoding="utf-8").splitlines()
    hint = lines.index("# JARVIS_BRIEFING_TIME=")
    assert lines[hint + 1] == "JARVIS_BRIEFING_TIME=09:00"
    assert "JARVIS_CLAUDE_PERMISSION_MODE=auto" in lines
    assert lines[0] == "# 複製成 .env 後填入。"
    assert not (env_file.parent / ".env.tmp").exists()


def test_write_env_replaces_existing_and_collapses_duplicates(env_file: Path) -> None:
    env_file.write_text("A=1\nJARVIS_HOME_LOCATION=臺北市\nJARVIS_HOME_LOCATION=臺南市", "utf-8")
    write_env(env_file, {"JARVIS_HOME_LOCATION": "臺中市"})
    assert env_file.read_text(encoding="utf-8") == "A=1\nJARVIS_HOME_LOCATION=臺中市\n"


def test_write_env_appends_and_handles_missing_trailing_newline(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("A=1", encoding="utf-8")
    write_env(path, {"JARVIS_IDLE_RESET_MINUTES": "30"})
    assert path.read_text(encoding="utf-8") == "A=1\nJARVIS_IDLE_RESET_MINUTES=30\n"


def test_write_env_none_comments_out_for_default(env_file: Path) -> None:
    write_env(env_file, {"JARVIS_CWA_API_KEY": None})
    text = env_file.read_text(encoding="utf-8")
    assert "CWA-OLD-KEY" not in text
    assert "# JARVIS_CWA_API_KEY=\n" in text


def test_write_env_quotes_values_with_spaces(env_file: Path) -> None:
    write_env(env_file, {"JARVIS_HOME_LOCATION": "a b#c"})
    assert "JARVIS_HOME_LOCATION='a b#c'\n" in env_file.read_text(encoding="utf-8")
    assert load(env_file).home_location == "a b#c"


@pytest.mark.parametrize(
    ("key", "raw", "expected"),
    [
        ("JARVIS_BRIEFING_TIME", "09:00", "09:00"),
        ("JARVIS_BRIEFING_TIME", "9:30", "09:30"),
        ("JARVIS_HOME_LOCATION", "台中", "臺中市"),
        ("JARVIS_MEETING_REMIND_MINUTES", "15", "15"),
        ("JARVIS_IDLE_RESET_MINUTES", " 2.5 ", "2.5"),
        ("JARVIS_CWA_API_KEY", "CWA-1234-ABCD", "CWA-1234-ABCD"),
        ("JARVIS_BRIEFING_TIME", "", None),
    ],
)
def test_normalize_accepts(key: str, raw: str, expected: str | None) -> None:
    assert normalize(key, raw) == expected


@pytest.mark.parametrize(
    ("key", "raw", "message"),
    [
        ("JARVIS_CLAUDE_PERMISSION_MODE", "bypassPermissions", "不能從這裡修改"),
        ("JARVIS_DATA_DIR", "D:\\", "不能從這裡修改"),
        ("JARVIS_CLAUDE_TOOLS", "default", "不能從這裡修改"),
        ("JARVIS_BRIEFING_TIME", "九點", "HH:MM"),
        ("JARVIS_BRIEFING_TIME", "25:00", "HH:MM"),
        ("JARVIS_MEETING_REMIND_MINUTES", "0", "大於 0"),
        ("JARVIS_IDLE_RESET_MINUTES", "abc", "大於 0"),
        ("JARVIS_HOME_LOCATION", "新竹", "新竹市、新竹縣"),
        ("JARVIS_HOME_LOCATION", "東京", "對不到唯一的縣市"),
        ("JARVIS_CWA_API_KEY", "a b", "格式不對"),
        ("JARVIS_HOME_LOCATION", "臺北市\nJARVIS_CLAUDE_PERMISSION_MODE=x", "不能換行"),
    ],
)
def test_normalize_rejects(key: str, raw: str, message: str) -> None:
    with pytest.raises(SettingError, match=message):
        normalize(key, raw)


def test_update_reports_old_and_new_and_hides_secret(env_file: Path) -> None:
    result = update({"JARVIS_BRIEFING_TIME": "9:00", "JARVIS_CWA_API_KEY": "CWA-NEW-KEY"}, env_file)
    changed = {c["key"]: c for c in result["changed"]}
    assert changed["JARVIS_BRIEFING_TIME"]["old"] == "08:00"
    assert changed["JARVIS_BRIEFING_TIME"]["new"] == "09:00"
    assert changed["JARVIS_CWA_API_KEY"]["old"] == "已設定"
    assert changed["JARVIS_CWA_API_KEY"]["new"] == "已設定"
    assert "CWA-" not in json.dumps(result, ensure_ascii=False)
    settings = load(env_file)
    assert settings.briefing_time == time(9, 0)
    assert settings.cwa_api_key is not None
    assert settings.cwa_api_key.get_secret_value() == "CWA-NEW-KEY"
    assert "warning" not in result


def test_update_writes_nothing_when_one_value_is_bad(env_file: Path) -> None:
    before = env_file.read_text(encoding="utf-8")
    with pytest.raises(SettingError):
        update({"JARVIS_BRIEFING_TIME": "09:00", "JARVIS_HOME_LOCATION": "東京"}, env_file)
    assert env_file.read_text(encoding="utf-8") == before


def test_update_warns_when_env_var_shadows(env_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_BRIEFING_TIME", "07:00")
    result = update({"JARVIS_BRIEFING_TIME": "09:00"}, env_file)
    assert "JARVIS_BRIEFING_TIME" in result["warning"]


def test_describe_never_includes_secret_value(env_file: Path) -> None:
    items = {i["key"]: i for i in describe(load(env_file))}
    assert items["JARVIS_CWA_API_KEY"] == {
        "key": "JARVIS_CWA_API_KEY",
        "label": "中央氣象署授權碼",
        "secret": True,
        "is_set": True,
    }
    assert items["JARVIS_BRIEFING_TIME"]["value"] == "08:00"
    assert "JARVIS_CLAUDE_PERMISSION_MODE" not in items


def _touch_later(path: Path) -> None:
    # 有些檔案系統的修改時間精度不夠，手動往後調，確保看得出變化
    stat = path.stat()
    os.utime(path, (stat.st_atime, stat.st_mtime + 5))


def test_live_settings_reloads_when_file_changes(env_file: Path) -> None:
    live = LiveSettings(load(env_file), env_file)
    assert live.current().briefing_time == time(8, 0)
    update({"JARVIS_BRIEFING_TIME": "09:15"}, env_file)
    _touch_later(env_file)
    assert live.current().briefing_time == time(9, 15)


def test_live_settings_keeps_old_values_when_file_is_invalid(env_file: Path) -> None:
    live = LiveSettings(load(env_file), env_file)
    with env_file.open("a", encoding="utf-8") as f:
        f.write("JARVIS_BRIEFING_TIME=nonsense\n")
    _touch_later(env_file)
    assert live.current().briefing_time == time(8, 0)


@pytest.mark.parametrize("tool", ["Write", "Edit"])
def test_secret_guard_blocks_writing_env(tool: str) -> None:
    assert secret_guard.check(tool, {"file_path": "C:\\Users\\me\\jarvis\\.env"})
    assert not secret_guard.check(tool, {"file_path": "C:\\Users\\me\\jarvis\\.env.example"})
    assert not secret_guard.check(tool, {"file_path": "C:\\Users\\me\\notes.txt"})


def test_update_setting_tool(env_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        server_module, "update", lambda changes: settings_io.update(changes, env_file)
    )
    result = server_module.update_setting("briefing_time", "09:00")
    assert result == {
        "setting": "briefing_time",
        "label": "早安簡報時間",
        "old": "08:00",
        "new": "09:00",
    }
    with pytest.raises(SettingError):
        server_module.update_setting("home_location", "東京")


def test_update_setting_is_registered_as_reversible() -> None:
    tools = asyncio.run(server_module.server.list_tools())
    [tool] = [t for t in tools if t.name == "update_setting"]
    assert tool.meta == {"jarvis/permission": "reversible"}


def _events(stream: io.StringIO) -> list[dict[str, Any]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_desktop_settings_get_and_set(env_file: Path) -> None:
    stream = io.StringIO()
    live = LiveSettings(load(env_file), env_file)
    chat = DesktopChat(JsonDisplay(stream), idle_limit_s=1200, live=live)

    assert chat.handle_line(json.dumps({"type": "settings_get"}))
    [shown] = _events(stream)
    assert shown["type"] == "settings"
    assert "CWA-OLD-KEY" not in stream.getvalue()

    stream.truncate(0)
    stream.seek(0)
    values = {"JARVIS_BRIEFING_TIME": "09:00", "JARVIS_HOME_LOCATION": "台南"}
    chat.handle_line(json.dumps({"type": "settings_set", "values": values}))
    saved, refreshed = _events(stream)
    assert saved["type"] == "settings_saved"
    assert [c["new"] for c in saved["changed"]] == ["09:00", "臺南市"]
    assert refreshed["type"] == "settings"
    assert load(env_file).home_location == "臺南市"

    stream.truncate(0)
    stream.seek(0)
    chat.handle_line(json.dumps({"type": "settings_set", "values": {"JARVIS_DATA_DIR": "x"}}))
    [error] = _events(stream)
    assert error["type"] == "settings_error"
    assert "不能從這裡修改" in error["text"]
