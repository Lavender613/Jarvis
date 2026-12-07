import json
from pathlib import Path

from jarvis.brain.base import PermissionDecision, PermissionRequest, TextDelta, ToolUse
from jarvis.log import LOG_FILE, TurnRecord, log_event, logger, setup_logging


def test_log_event_writes_one_json_line(tmp_path: Path) -> None:
    path = setup_logging(tmp_path / "logs")
    try:
        log_event("turn", text="整理下載資料夾", total_s=1.5)
        log_event("stop")
    finally:
        for handler in logger.handlers[:]:
            handler.close()
            logger.removeHandler(handler)

    assert path == tmp_path / "logs" / LOG_FILE
    first, second = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    assert first["event"] == "turn"
    assert first["level"] == "INFO"
    assert first["text"] == "整理下載資料夾"
    assert first["total_s"] == 1.5
    assert "ts" in first
    assert second["event"] == "stop"
    # 不往 root logger 傳，終端機不會被日誌打斷
    assert logger.propagate is False


def test_turn_record_marks_first_text_tools_and_permissions() -> None:
    turn = TurnRecord("刪掉暫存檔")
    turn.on_event(ToolUse("Glob"))
    turn.on_event(TextDelta(""))
    turn.on_event(TextDelta("好的"))
    turn.on_event(TextDelta("，完成"))
    turn.on_permission(
        PermissionRequest("Bash", {"command": "del x"}), PermissionDecision(allow=False), 2.0
    )

    fields = turn.fields(is_error=False, claude_ms=1200)
    assert fields["text"] == "刪掉暫存檔"
    assert fields["tools"] == ["Glob"]
    assert fields["permissions"] == [{"tool": "Bash", "allow": False, "wait_s": 2.0}]
    assert fields["permission_wait_s"] == 2.0
    assert fields["claude_duration_ms"] == 1200
    # 第一個事件是工具呼叫，首字要等到第一段非空文字
    assert fields["first_event_s"] is not None and fields["first_text_s"] is not None
    assert fields["first_event_s"] <= fields["first_text_s"] <= fields["total_s"]


def test_turn_record_without_text_has_no_first_text() -> None:
    fields = TurnRecord("x").fields(is_error=True, claude_ms=None)
    assert fields["first_text_s"] is None
    assert fields["first_event_s"] is None
    assert fields["is_error"] is True


def test_turn_record_marks_english_answer() -> None:
    turn = TurnRecord("關掉 Chrome")
    assert turn.fields(
        is_error=False, claude_ms=None, answer="I didn't close Chrome, it was blocked."
    )["english"]
    assert not turn.fields(is_error=False, claude_ms=None, answer="Chrome 已經關掉了。")["english"]
    # 出錯時 result 是錯誤訊息，不算回答
    assert not turn.fields(
        is_error=True, claude_ms=None, answer="Something went wrong with the CLI"
    )["english"]
