"""桌面外殼的背景模式（決定紀錄 025）：JSON 輸出、排程鎖、結束指令。"""

import asyncio
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from jarvis.__main__ import wait_for_quit
from jarvis.scheduler.lock import SchedulerLock
from jarvis.ui.display import JsonDisplay, TerminalDisplay


def test_json_display_writes_one_ascii_line_per_event() -> None:
    stream = io.StringIO()
    display = JsonDisplay(stream)
    display.notice("提醒 09:00", "開會\n帶筆電")
    display.warn("通知失敗")
    lines = stream.getvalue().splitlines()
    assert len(lines) == 2
    assert all(line.isascii() for line in lines)
    first, second = (json.loads(line) for line in lines)
    assert first["type"] == "notice"
    assert first["title"] == "提醒 09:00" and first["body"] == "開會\n帶筆電"
    assert "ts" in first
    assert second == {"type": "warning", "ts": second["ts"], "text": "通知失敗"}


def test_terminal_display_indents_multiline_body(capsys: pytest.CaptureFixture[str]) -> None:
    TerminalDisplay().notice("早安簡報", "早安。\n天氣：晴。")
    assert "[早安簡報] 早安。\n  天氣：晴。" in capsys.readouterr().out


def test_scheduler_lock_allows_only_one_holder(tmp_path: Path) -> None:
    first = SchedulerLock(tmp_path)
    second = SchedulerLock(tmp_path)
    assert first.acquire()
    assert first.acquire()  # 同一個物件重複拿不會卡住自己
    assert not second.acquire()
    first.release()
    assert second.acquire()
    second.release()


def test_scheduler_lock_blocks_other_process(tmp_path: Path) -> None:
    lock = SchedulerLock(tmp_path)
    assert lock.acquire()
    try:
        code = (
            "import sys; from pathlib import Path;"
            "from jarvis.scheduler.lock import SchedulerLock;"
            "print(SchedulerLock(Path(sys.argv[1])).acquire())"
        )
        result = subprocess.run(
            [sys.executable, "-c", code, str(tmp_path)],
            capture_output=True,
            text=True,
            check=True,
            cwd=Path(__file__).resolve().parents[1],
        )
        assert result.stdout.strip() == "False"
    finally:
        lock.release()


@pytest.mark.parametrize("lines", [["", ""], ["hello\n", "quit\n"], ["quit\r\n"]])
def test_wait_for_quit_returns_on_quit_or_eof(lines: list[str]) -> None:
    feed = iter(lines)
    asyncio.run(asyncio.wait_for(wait_for_quit(lambda: next(feed)), timeout=5))
