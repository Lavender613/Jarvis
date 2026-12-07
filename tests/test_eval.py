from pathlib import Path

import pytest

from evals.run_eval import load_commands, score


def test_jarvis_tool_short_name_matches() -> None:
    assert score(("get_time",), ["mcp__jarvis__get_time"])
    assert not score(("get_time",), ["Bash"])


def test_shell_accepts_bash_or_powershell() -> None:
    assert score(("shell",), ["PowerShell"])
    assert score(("shell",), ["Bash"])
    assert not score(("shell",), ["Glob"])


def test_only_first_tool_counts() -> None:
    assert not score(("get_weather",), ["Bash", "mcp__jarvis__get_weather"])


def test_helper_tools_are_skipped() -> None:
    assert score(("get_weather",), ["ToolSearch", "mcp__jarvis__get_weather"])
    assert score(("none",), ["AskUserQuestion"])


def test_no_tool_needs_none() -> None:
    assert score(("none",), [])
    assert score(("shell", "none"), [])
    assert not score(("shell",), [])
    assert not score(("none",), ["Bash"])


def test_commands_file_is_valid() -> None:
    commands = load_commands()
    assert len(commands) >= 50
    assert all(c.tools for c in commands)


def test_missing_tools_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "commands.yaml"
    path.write_text(
        "commands:\n  - {id: 1, text: a, level: read, behavior: do, tools: [], expect: x}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="沒有填 tools"):
        load_commands(path)
