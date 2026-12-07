import json
import subprocess
import sys
from pathlib import Path

import pytest

from jarvis.safety import action_guard
from jarvis.safety.action_guard import check, decide

GUARD_SCRIPT = Path(action_guard.__file__)


@pytest.mark.parametrize(
    ("tool", "command"),
    [
        # 關機、登出
        ("PowerShell", "shutdown /s /t 1800"),
        ("PowerShell", "shutdown.exe /r /t 0"),
        ("Bash", "sleep 5 && shutdown -s -t 60"),
        ("PowerShell", "Stop-Computer -Force"),
        ("PowerShell", "Restart-Computer"),
        ("PowerShell", "logoff"),
        # 結束程式
        ("PowerShell", "Stop-Process -Name chrome -Force"),
        ("PowerShell", "Get-Process ms-teams | Stop-Process"),
        ("PowerShell", "Get-Process chrome | ForEach-Object { $_.Kill() }"),
        ("PowerShell", "taskkill /IM chrome.exe /F"),
        ("Bash", "taskkill //IM Teams.exe //F"),
        ("PowerShell", "Get-Process chrome | ForEach-Object { [void]$_.CloseMainWindow() }"),
        ("Bash", "pkill chrome"),
        # 安裝套件、軟體
        ("Bash", "cd /c/Users/User/jarvis && uv add requests"),
        ("PowerShell", "uv pip install requests"),
        ("Bash", "pip install requests"),
        ("Bash", "python -m pip install --upgrade pip"),
        ("Bash", "npm install -g typescript"),
        ("PowerShell", "winget install Spotify.Spotify"),
        ("PowerShell", "winget upgrade --all"),
        ("PowerShell", "Install-Module PSWindowsUpdate -Force"),
        ("PowerShell", "Get-WindowsUpdate -Install -AcceptAll"),
        ("PowerShell", "UsoClient StartInstall"),
        ("PowerShell", "msiexec /i setup.msi /quiet"),
        # 推送、發布
        ("Bash", "git add . && git commit -m x && git push -u origin main"),
        ("Bash", "gh repo create jarvis --private --source . --push"),
        ("Bash", "gh pr create --fill"),
        ("PowerShell", "Send-MailMessage -To a@b.c -Subject hi -SmtpServer s"),
        ("Bash", "curl -X POST https://example.com/api -d '{}'"),
        ("Bash", "curl --data-binary @a.json https://example.com"),
        ("PowerShell", "Invoke-RestMethod https://example.com -Method Post -Body $b"),
        # 系統設定
        ("PowerShell", "reg add HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run /v X"),
        (
            "PowerShell",
            "Remove-ItemProperty -Path HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run "
            "-Name Spotify",
        ),
        ("PowerShell", "Set-ItemProperty -Path HKCU:\\Software\\X -Name Y -Value 0"),
        ("PowerShell", "Stop-Service wuauserv"),
        ("PowerShell", "sc.exe config wuauserv start= disabled"),
        ("PowerShell", "schtasks /create /tn x /tr y /sc daily"),
        ("PowerShell", "Disable-ScheduledTask -TaskName x"),
    ],
)
def test_risky_actions_need_confirmation(tool: str, command: str) -> None:
    assert check(tool, command) is not None


@pytest.mark.parametrize(
    ("tool", "command"),
    [
        ("PowerShell", "Get-Process chrome | Measure-Object"),
        ("PowerShell", 'tasklist /FI "IMAGENAME eq chrome.exe"'),
        ("PowerShell", "Get-ItemProperty HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run"),
        ("PowerShell", "reg query HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run"),
        ("PowerShell", "Get-Service wuauserv"),
        ("PowerShell", "winget list spotify"),
        ("PowerShell", "Start-Process ms-settings:windowsupdate"),
        ("Bash", "git status && git log --oneline -5 && git remote -v"),
        ("Bash", "pip list"),
        ("Bash", "uv run pytest"),
        ("Bash", "uv sync"),
        ("Bash", "curl -s https://example.com"),
        ("Bash", "curl -sL -o page.html https://example.com"),
        ("PowerShell", "Invoke-WebRequest https://example.com -UseBasicParsing"),
        ("Bash", "echo 'do not shutdown now'"),
        ("Bash", "grep -r kill src/"),
        ("PowerShell", "Get-Content shutdown.log"),
        ("Bash", "npm run build"),
    ],
)
def test_harmless_commands_pass(tool: str, command: str) -> None:
    assert check(tool, command) is None


def test_other_tools_are_ignored() -> None:
    assert check("Read", "shutdown /s") is None


def test_decide_returns_ask_output() -> None:
    result = decide({"tool_name": "Bash", "tool_input": {"command": "git push"}})
    assert result is not None
    output = result["hookSpecificOutput"]
    assert isinstance(output, dict)
    assert output["hookEventName"] == "PreToolUse"
    assert output["permissionDecision"] == "ask"
    assert "推送" in str(output["permissionDecisionReason"])


def test_decide_without_command_stays_silent() -> None:
    assert decide({"tool_name": "Bash", "tool_input": {}}) is None


def _run_script(stdin: bytes) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, str(GUARD_SCRIPT)], input=stdin, capture_output=True, check=True
    )


def test_script_reads_utf8_and_writes_ascii() -> None:
    payload = {"tool_name": "PowerShell", "tool_input": {"command": "Stop-Process -Name 音樂"}}
    out = _run_script(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    out.stdout.decode("ascii")
    assert json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"] == "ask"


def test_script_silent_for_harmless_command() -> None:
    payload = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
    assert _run_script(json.dumps(payload).encode("utf-8")).stdout == b""


def test_script_asks_when_input_is_broken() -> None:
    out = _run_script(b"not json")
    assert json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"] == "ask"
    assert b"action_guard" in out.stderr
