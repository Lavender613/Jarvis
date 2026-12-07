import asyncio
import sys
from datetime import datetime

import pytest

import jarvis.tools.server as server_module
from jarvis.tools.server import get_time, open_app, server


def test_get_time_returns_local_time() -> None:
    result = get_time()
    now = datetime.fromisoformat(result["iso"])
    assert now.tzinfo is not None
    assert abs((datetime.now().astimezone() - now).total_seconds()) < 5
    assert result["date"] == now.strftime("%Y-%m-%d")
    assert result["weekday"] in "一二三四五六日"


def test_get_time_is_registered_as_read() -> None:
    [tool] = [t for t in asyncio.run(server.list_tools()) if t.name == "get_time"]
    assert tool.meta == {"jarvis/permission": "read"}
    assert tool.annotations is not None and tool.annotations.read_only_hint is True


FAKE_APPS = [
    {"name": "記事本", "app_id": "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"},
    {"name": "Notepad++", "app_id": "notepad++.exe"},
    {"name": "Microsoft Teams", "app_id": "MSTeams!MSTeams"},
    {"name": "Microsoft Teams (personal)", "app_id": "MicrosoftTeams!MicrosoftTeams"},
    {"name": "Visual Studio Code", "app_id": "Microsoft.VisualStudioCode"},
]


@pytest.fixture
def launched(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """把開始功能表換成假資料，並記錄開了哪些 AppID，不會真的開程式。"""
    calls: list[str] = []
    monkeypatch.setattr(server_module, "_start_apps", lambda: FAKE_APPS)
    monkeypatch.setattr(server_module, "_launch", calls.append)
    return calls


def test_open_app_exact_match(launched: list[str]) -> None:
    assert open_app("記事本") == {"status": "opened", "name": "記事本"}
    assert launched == ["Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"]


def test_open_app_exact_match_wins_over_partial(launched: list[str]) -> None:
    # 「Microsoft Teams」同時是兩個程式名稱的一部分，完全相同的優先
    assert open_app("microsoft  teams")["name"] == "Microsoft Teams"
    assert launched == ["MSTeams!MSTeams"]


def test_open_app_single_partial_match(launched: list[str]) -> None:
    assert open_app("studio code") == {"status": "opened", "name": "Visual Studio Code"}
    assert launched == ["Microsoft.VisualStudioCode"]


def test_open_app_ambiguous_does_not_launch(launched: list[str]) -> None:
    result = open_app("Teams")
    assert result["status"] == "ambiguous"
    assert result["candidates"] == ["Microsoft Teams", "Microsoft Teams (personal)"]
    assert launched == []


def test_open_app_not_found(launched: list[str]) -> None:
    assert open_app("不存在的程式")["status"] == "not_found"
    assert open_app("  ")["status"] == "not_found"
    assert launched == []


def test_open_app_is_registered_as_reversible() -> None:
    [tool] = [t for t in asyncio.run(server.list_tools()) if t.name == "open_app"]
    assert tool.meta == {"jarvis/permission": "reversible"}
    assert tool.annotations is not None
    assert tool.annotations.read_only_hint is False
    assert tool.annotations.destructive_hint is False


@pytest.mark.skipif(sys.platform != "win32", reason="Get-StartApps 只有 Windows 有")
def test_start_apps_reads_real_start_menu() -> None:
    apps = server_module._start_apps()  # pyright: ignore[reportPrivateUsage]
    assert apps
    assert all(app["name"] and app["app_id"] for app in apps)
