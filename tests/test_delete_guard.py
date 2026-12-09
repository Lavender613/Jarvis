import json
import subprocess
import sys
from pathlib import Path

import pytest

from jarvis.safety import delete_guard
from jarvis.safety.delete_guard import check, decide

GUARD_SCRIPT = Path(delete_guard.__file__)


@pytest.mark.parametrize(
    ("tool", "command"),
    [
        ("Bash", "rm /c/Users/User/a.txt"),
        ("Bash", "ls && rm -rf build/"),
        ("Bash", "find . -name '*.tmp' -delete"),
        ("Bash", "find . -name '*.log' | xargs rm"),
        ("Bash", "rmdir old"),
        ("Bash", "git rm notes.md"),
        ("Bash", "git clean -fd"),
        ("Bash", "python -c \"import os; os.remove('a.txt')\""),
        ("Bash", "python -c \"import shutil; shutil.rmtree('x')\""),
        ("PowerShell", "Remove-Item -LiteralPath C:\\temp\\a.txt"),
        ("PowerShell", "Get-ChildItem *.zip | Where-Object { $_.Length -gt 0 } | remove-item"),
        ("PowerShell", "Get-ChildItem *.zip | ForEach-Object { del $_ }"),
        ("PowerShell", "if (Test-Path $p) { ri $p }"),
        ("PowerShell", "Remove-ItemProperty -Path HKCU:\\Software\\X -Name Y"),
        ("PowerShell", "Clear-Content log.txt"),
        ("PowerShell", "Clear-RecycleBin -Force"),
        ("PowerShell", "[System.IO.File]::Delete('C:\\a.txt')"),
        ("PowerShell", "(Get-Item a.txt).Delete()"),
        (
            "PowerShell",
            "[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($p, 'OnlyErrorDialogs', "
            "'SendToRecycleBin')",
        ),
        ("PowerShell", "cmd /c del /q C:\\temp\\*.tmp"),
        ("PowerShell", "rd /s /q C:\\temp\\old"),
    ],
)
def test_delete_commands_need_confirmation(tool: str, command: str, tmp_path: Path) -> None:
    assert check(tool, command, tmp_path) is not None


@pytest.mark.parametrize(
    ("tool", "command"),
    [
        ("PowerShell", "Move-Item a.txt D:\\backup\\ -Force"),
        ("PowerShell", "Copy-Item src\\* dst\\ -Recurse -Force"),
        ("Bash", "mv -f a.txt b.txt"),
        ("Bash", "cp -rf src dst"),
    ],
)
def test_force_overwrite_needs_confirmation(tool: str, command: str, tmp_path: Path) -> None:
    assert check(tool, command, tmp_path) is not None


@pytest.mark.parametrize(
    ("tool", "command"),
    [
        ("PowerShell", "Get-ChildItem -Recurse -Force | Sort-Object Length"),
        ("PowerShell", "Get-Date -Format 'yyyy-MM-dd'"),
        ("PowerShell", "Move-Item a.txt D:\\backup\\"),
        ("PowerShell", "Get-Process | Out-Null; dir 2>$null"),
        ("PowerShell", "$items | Where-Object { $_.Name -like '*rm*' }"),
        ("Bash", "git rm --cached secret.env"),
        ("Bash", "ls -la /c/Users/User/Downloads | sort -k5 -n"),
        ("Bash", "echo hi > /dev/null 2>&1"),
        ("Bash", "cat a.txt >> log.txt"),
        ("Bash", 'python -c "print(1 if 2 > 1 else 0)"'),
        ("Bash", "npm run format && npm run perform"),
        ("Bash", "mv a.txt new-folder/"),
    ],
)
def test_harmless_commands_pass(tool: str, command: str, tmp_path: Path) -> None:
    assert check(tool, command, tmp_path) is None


def test_redirect_onto_existing_file_needs_confirmation(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("舊內容", encoding="utf-8")
    assert check("Bash", "echo new > notes.txt", tmp_path) is not None
    assert check("PowerShell", 'Get-Date > "notes.txt"', tmp_path) is not None
    # 新檔案不算覆蓋
    assert check("Bash", "echo new > fresh.txt", tmp_path) is None


def test_other_tools_are_ignored(tmp_path: Path) -> None:
    assert check("Read", "rm -rf /", tmp_path) is None


def test_decide_returns_ask_output(tmp_path: Path) -> None:
    payload = {"tool_name": "Bash", "tool_input": {"command": "rm a.txt"}, "cwd": str(tmp_path)}
    result = decide(payload)
    assert result is not None
    output = result["hookSpecificOutput"]
    assert isinstance(output, dict)
    assert output["hookEventName"] == "PreToolUse"
    assert output["permissionDecision"] == "ask"


def test_decide_without_command_stays_silent() -> None:
    assert decide({"tool_name": "Bash", "tool_input": {}}) is None


def _run_script(stdin: bytes) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, str(GUARD_SCRIPT)], input=stdin, capture_output=True, check=True
    )


def test_script_reads_utf8_and_writes_ascii(tmp_path: Path) -> None:
    payload = {
        "tool_name": "PowerShell",
        "tool_input": {"command": "Remove-Item 'C:\\下載\\報告.txt'"},
        "cwd": str(tmp_path),
    }
    out = _run_script(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    out.stdout.decode("ascii")
    assert json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"] == "ask"


def test_script_silent_for_harmless_command(tmp_path: Path) -> None:
    payload = {"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": str(tmp_path)}
    assert _run_script(json.dumps(payload).encode("utf-8")).stdout == b""


def test_script_asks_when_input_is_broken() -> None:
    out = _run_script(b"not json")
    assert json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"] == "ask"
    assert b"delete_guard" in out.stderr


@pytest.mark.parametrize(
    "command",
    [
        'Set-Content notes.txt "new"',
        "Set-Content -Path notes.txt -Value 'new'",
        "Set-Content -Value 'new' -LiteralPath .\\notes.txt",
        "Set-Content -Path:notes.txt -Value new",
        "Get-Date | Out-File notes.txt",
        "Get-Date | Out-File -Encoding utf8 -FilePath notes.txt",
        "Get-Date | out-file notes.txt; Get-Item notes.txt",
    ],
)
def test_content_cmdlet_onto_existing_file_needs_confirmation(command: str, tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("舊內容", encoding="utf-8")
    reason = check("PowerShell", command, tmp_path)
    assert reason is not None
    assert "notes.txt" in reason


@pytest.mark.parametrize(
    "command",
    [
        'Set-Content fresh.txt "new"',
        "Get-Date | Out-File -FilePath fresh.txt",
        "Get-Date | Out-File notes.txt -Append",
        "Get-Date | Out-File notes.txt -NoClobber",
        "Get-Date | Out-File -Append:$true notes.txt",
        "Add-Content notes.txt 'more'",
        "Get-Content notes.txt | Select-String Set-Content",
    ],
)
def test_content_cmdlet_without_overwrite_passes(command: str, tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("舊內容", encoding="utf-8")
    assert check("PowerShell", command, tmp_path) is None


@pytest.mark.parametrize(
    "command",
    [
        "Set-Content $path 'new'",
        "Set-Content -Path (Join-Path $HOME a.txt) -Value x",
        "Set-Content *.txt ''",
    ],
)
def test_content_cmdlet_with_unknown_target_needs_confirmation(
    command: str, tmp_path: Path
) -> None:
    reason = check("PowerShell", command, tmp_path)
    assert reason is not None
    assert "看不出目標" in reason


def test_write_onto_existing_file_needs_confirmation(tmp_path: Path) -> None:
    target = tmp_path / "notes.txt"
    target.write_text("舊內容", encoding="utf-8")
    payload = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(target), "content": "新內容"},
        "cwd": str(tmp_path),
    }
    result = decide(payload)
    assert result is not None
    output = result["hookSpecificOutput"]
    assert isinstance(output, dict)
    assert output["permissionDecision"] == "ask"
    assert str(target) in str(output["permissionDecisionReason"])


def test_write_new_file_passes(tmp_path: Path) -> None:
    payload = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(tmp_path / "fresh.txt"), "content": "x"},
        "cwd": str(tmp_path),
    }
    assert decide(payload) is None


def test_edit_is_not_guarded(tmp_path: Path) -> None:
    # Edit 只改一部分，照人設「小設定直接改」不詢問（決定紀錄 030）
    target = tmp_path / "notes.txt"
    target.write_text("舊內容", encoding="utf-8")
    payload = {
        "tool_name": "Edit",
        "tool_input": {"file_path": str(target), "old_string": "舊", "new_string": "新"},
        "cwd": str(tmp_path),
    }
    assert decide(payload) is None
    assert "Edit" not in delete_guard.GUARDED_TOOLS
