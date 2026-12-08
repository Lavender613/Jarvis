import json
import subprocess
import sys
from pathlib import Path

import pytest

from jarvis.safety import secret_guard
from jarvis.safety.secret_guard import check, decide

GUARD_SCRIPT = Path(secret_guard.__file__)


@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [
        ("Read", {"file_path": "C:\\Users\\User\\jarvis\\.env"}),
        ("Read", {"file_path": "/c/Users/User/jarvis/.env"}),
        ("Read", {"file_path": "C:\\jarvis\\.env.local"}),
        ("Read", {"file_path": "C:\\jarvis\\.ENV"}),
        ("Grep", {"pattern": "KEY", "path": "C:\\jarvis\\.env"}),
        ("Grep", {"pattern": "KEY", "path": "C:\\jarvis", "glob": ".env"}),
        ("Bash", {"command": "cat ~/jarvis/.env"}),
        ("Bash", {"command": "grep CWA .env | head -1"}),
        ("PowerShell", {"command": "Get-Content C:\\Users\\User\\jarvis\\.env"}),
        ("PowerShell", {"command": "type .env"}),
        ("PowerShell", {"command": "Get-Content 'C:\\jarvis\\.env' | Select-String KEY"}),
        ("PowerShell", {"command": "Copy-Item .env.example x; Get-Content .env.production"}),
        # Google 登入憑證（決定紀錄 023）
        ("Read", {"file_path": "C:\\Users\\User\\jarvis\\data\\google_token.json"}),
        ("Read", {"file_path": "C:\\jarvis\\data\\Google_Client_Secret.json"}),
        ("Grep", {"pattern": "refresh", "path": "C:\\jarvis\\data", "glob": "google_token.json"}),
        ("Bash", {"command": "cat data/google_token.json"}),
        ("PowerShell", {"command": "Get-Content data\\google_token.json | ConvertFrom-Json"}),
    ],
)
def test_reading_env_is_blocked(tool: str, tool_input: dict[str, object]) -> None:
    assert check(tool, tool_input)


@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [
        ("Read", {"file_path": "C:\\jarvis\\.env.example"}),
        ("Read", {"file_path": "C:\\jarvis\\.envrc"}),
        ("Read", {"file_path": "C:\\jarvis\\prod.env"}),
        ("Read", {"file_path": "C:\\jarvis\\jarvis\\config.py"}),
        ("Grep", {"pattern": "\\.env", "path": "C:\\jarvis\\jarvis"}),
        ("Bash", {"command": "cat .env.example"}),
        ("Bash", {"command": "python -c \"import os; print(os.environ['PATH'])\""}),
        ("PowerShell", {"command": "$env:PATH"}),
        ("PowerShell", {"command": "Get-ChildItem C:\\jarvis"}),
        ("Read", {"file_path": "C:\\jarvis\\jarvis\\tools\\google_auth.py"}),
        # 不是讀檔的工具不管
        ("Glob", {"pattern": "**/.env"}),
    ],
)
def test_other_access_passes(tool: str, tool_input: dict[str, object]) -> None:
    assert not check(tool, tool_input)


def test_decide_returns_deny_output() -> None:
    result = decide({"tool_name": "Read", "tool_input": {"file_path": ".env"}})
    assert result is not None
    output = result["hookSpecificOutput"]
    assert isinstance(output, dict)
    assert output["permissionDecision"] == "deny"
    assert ".env" in output["permissionDecisionReason"]


def test_decide_without_input_stays_silent() -> None:
    assert decide({"tool_name": "Read"}) is None


def _run_script(stdin: bytes) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, str(GUARD_SCRIPT)], input=stdin, capture_output=True, check=True
    )


def test_script_reads_utf8_and_writes_ascii() -> None:
    payload = {"tool_name": "Read", "tool_input": {"file_path": "C:\\專案\\.env"}}
    out = _run_script(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    out.stdout.decode("ascii")
    assert json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_script_silent_for_other_files() -> None:
    payload = {"tool_name": "Read", "tool_input": {"file_path": "C:\\a.txt"}}
    assert _run_script(json.dumps(payload).encode("utf-8")).stdout == b""


def test_script_denies_when_input_is_broken() -> None:
    out = _run_script(b"not json")
    assert json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert b"secret_guard" in out.stderr
