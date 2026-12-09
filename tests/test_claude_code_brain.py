import asyncio
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from jarvis.__main__ import decide_in_terminal, reset_reason
from jarvis.brain.base import (
    AskPermission,
    BrainError,
    PermissionDecision,
    PermissionRequest,
    TextDelta,
    ToolResult,
    ToolUse,
    TurnDone,
)
from jarvis.brain.claude_code import (
    SETTINGS_FILE,
    ClaudeCodeBrain,
    claude_settings,
    default_command,
    init_summary,
    mcp_config,
    parse_event,
)
from jarvis.config import get_settings
from jarvis.memory.context import EMPTY_NOTE, UPDATED_NOTE, store_context
from jarvis.memory.store import MemoryStore

# 假的 claude：照 stream-json 格式回應。
# 一般訊息回一個工具呼叫、兩段文字和 result；「權限:工具名」會先送 can_use_tool，
# 收到 JARVIS 的回覆後，把回覆原樣放進 result 讓測試檢查。
FAKE_CLAUDE = textwrap.dedent(
    """
    import json, sys

    def out(ev):
        print(json.dumps(ev, ensure_ascii=False), flush=True)

    def read():
        line = sys.stdin.readline()
        return json.loads(line) if line else None

    QUESTION = {"questions": [{"question": "要哪個顏色？", "header": "顏色",
                               "options": [{"label": "紅"}, {"label": "藍"}],
                               "multiSelect": False}]}
    inited = False
    turn = 0
    out({"type": "system", "subtype": "init"})
    while (msg := read()) is not None:
        if msg["type"] == "control_request":
            inited = inited or msg["request"]["subtype"] == "initialize"
            out({"type": "control_response",
                 "response": {"subtype": "success", "request_id": msg["request_id"]}})
            continue
        turn += 1
        text = msg["message"]["content"]
        if text == "/clear":
            # 真的 Claude Code 會換新 session、回空字串；這裡把輪數歸零代表清空
            import os
            turn = 0
            failed = bool(os.environ.get("FAKE_CLEAR_FAIL"))
            out({"type": "result", "subtype": "error_during_execution" if failed else "success",
                 "is_error": failed, "result": "清空失敗" if failed else ""})
            continue
        if text == "崩潰":
            print("模擬錯誤", file=sys.stderr, flush=True)
            sys.exit(3)
        if text == "設定資料夾":
            import os
            out({"type": "result", "subtype": "success", "is_error": False,
                 "result": os.environ.get("CLAUDE_CONFIG_DIR", "")})
            continue
        if text.startswith("環境:"):
            import os
            out({"type": "result", "subtype": "success", "is_error": False,
                 "result": os.environ.get(text.split(":", 1)[1], "")})
            continue
        if text.startswith("權限:"):
            tool = text.split(":", 1)[1]
            tool_input = QUESTION if tool == "AskUserQuestion" else {"command": "del x"}
            out({"type": "control_request", "request_id": "perm1",
                 "request": {"subtype": "can_use_tool", "tool_name": tool, "input": tool_input,
                             "tool_use_id": "t1", "title": f"要執行 {tool}",
                             "decision_reason": "會刪除檔案",
                             "decision_reason_type": "hook" if tool == "Bash" else "rule"}})
            out({"type": "result", "subtype": "success", "is_error": False,
                 "result": json.dumps(read(), ensure_ascii=False)})
            continue
        out({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Glob", "input": {"pattern": "*.py"}}]}})
        for part in ("收到：", text):
            out({"type": "stream_event", "event": {"type": "content_block_delta",
                 "delta": {"type": "text_delta", "text": part}}})
        out({"type": "rate_limit_event"})
        out({"type": "result", "subtype": "success", "is_error": False,
             "result": f"第{turn}輪 init={inited}", "duration_ms": 5})
    """
)


@pytest.fixture
def fake_cli(tmp_path: Path) -> list[str]:
    script = tmp_path / "fake_claude.py"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    return [sys.executable, str(script)]


async def _collect(brain: ClaudeCodeBrain, text: str) -> list[object]:
    return [event async for event in brain.ask(text)]


async def _run_turns(brain: ClaudeCodeBrain, *texts: str) -> list[list[object]]:
    await brain.start()
    try:
        return [await _collect(brain, t) for t in texts]
    finally:
        await brain.close()


def _permission_reply(fake_cli: list[str], tool: str, ask: AskPermission | None) -> dict:
    """跑一輪「權限:工具名」，回傳 JARVIS 送給 Claude Code 的 control_response。"""
    brain = ClaudeCodeBrain(command=fake_cli, ask_permission=ask)
    [events] = asyncio.run(_run_turns(brain, f"權限:{tool}"))
    done = events[-1]
    assert isinstance(done, TurnDone)
    return json.loads(done.result)


def _scripted(*replies: str):
    answers = iter(replies)
    return lambda _prompt: next(answers)


def test_parse_event_ignores_unrelated() -> None:
    assert parse_event({"type": "system", "subtype": "init"}) == []
    assert parse_event({"type": "stream_event", "event": {"type": "message_start"}}) == []
    assert parse_event({"type": "assistant", "message": {"content": [{"type": "text"}]}}) == []


def test_parse_event_error_result() -> None:
    events = parse_event({"type": "result", "subtype": "error_max_turns", "is_error": False})
    assert events == [TurnDone(result="", is_error=True, duration_ms=None)]


def test_parse_event_tool_use_keeps_id() -> None:
    event = {
        "type": "assistant",
        "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}]},
    }
    assert parse_event(event) == [ToolUse("Bash", {}, "t1")]


def test_parse_event_tool_results() -> None:
    # 格式取自真實 Claude Code 輸出：內容可能是字串或 text 區塊清單
    event = {
        "type": "user",
        "message": {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": "ok"},
                {
                    "type": "tool_result",
                    "tool_use_id": "t2",
                    "is_error": True,
                    "content": [{"type": "text", "text": "第一行"}, {"type": "text", "text": "二"}],
                },
            ],
        },
    }
    assert parse_event(event) == [
        ToolResult("t1", False, "ok"),
        ToolResult("t2", True, "第一行\n二"),
    ]
    assert parse_event({"type": "user", "message": {"content": "純文字"}}) == []


def test_parse_event_result_lists_denied_tool_ids() -> None:
    event = {
        "type": "result",
        "subtype": "success",
        "result": "沒有關",
        "permission_denials": [{"tool_name": "PowerShell", "tool_use_id": "t1", "tool_input": {}}],
    }
    [done] = parse_event(event)
    assert isinstance(done, TurnDone)
    assert done.denied_ids == ("t1",)


def test_multiple_turns_on_one_process(fake_cli: list[str]) -> None:
    first, second = asyncio.run(_run_turns(ClaudeCodeBrain(command=fake_cli), "你好", "再一次"))

    assert first == [
        ToolUse("Glob", {"pattern": "*.py"}),
        TextDelta("收到："),
        TextDelta("你好"),
        # 啟動時已送出 initialize
        TurnDone(result="第1輪 init=True", is_error=False, duration_ms=5),
    ]
    # 同一個 process 接著回答，輪數往上加
    assert second[-1] == TurnDone(result="第2輪 init=True", is_error=False, duration_ms=5)


def test_process_crash_raises_with_stderr(fake_cli: list[str]) -> None:
    with pytest.raises(BrainError, match="模擬錯誤"):
        asyncio.run(_run_turns(ClaudeCodeBrain(command=fake_cli), "崩潰"))


def test_default_command_routes_permissions_to_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("jarvis.brain.claude_code.shutil.which", lambda _name: "claude")
    command = default_command()
    i = command.index("--permission-prompt-tool")
    assert command[i + 1] == "stdio"


def test_default_command_isolates_synced_components(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("jarvis.brain.claude_code.shutil.which", lambda _name: "claude")
    command = default_command("auto")
    settings = json.loads(command[command.index("--settings") + 1])
    assert settings["disableClaudeAiConnectors"] is True
    assert command[command.index("--setting-sources") + 1] == "user,local"
    i = command.index("--disallowedTools")
    assert command[i + 1] == "Agent"
    # JARVIS 記下的做法要靠 Skill 載入（決定紀錄 031）
    assert "Skill" not in command[i + 1 : command.index("--settings")]
    # 權限模式接在後面，不會被 --disallowedTools 當成要停用的工具
    assert command[command.index("--permission-mode") + 1] == "auto"


def test_default_command_limits_builtin_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("jarvis.brain.claude_code.shutil.which", lambda _name: "claude")
    command = default_command("auto")
    tools = command[command.index("--tools") + 1].split(",")
    assert "Bash" in tools
    assert "AskUserQuestion" in tools
    assert "CronCreate" not in tools
    assert "Skill" in tools
    # --tools 可接多個值，後面要緊接其他參數
    assert command[command.index("--tools") + 2].startswith("--")


def test_default_command_tools_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("jarvis.brain.claude_code.shutil.which", lambda _name: "claude")
    monkeypatch.setenv("JARVIS_CLAUDE_TOOLS", "default")
    get_settings.cache_clear()
    try:
        command = default_command("auto")
    finally:
        get_settings.cache_clear()
    assert command[command.index("--tools") + 1] == "default"


def test_default_command_loads_only_jarvis_mcp(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("jarvis.brain.claude_code.shutil.which", lambda _name: "claude")
    command = default_command("auto")
    config = json.loads(command[command.index("--mcp-config") + 1])
    assert list(config["mcpServers"]) == ["jarvis"]
    assert "--strict-mcp-config" in command
    # --mcp-config 可接多個值，後面要緊接其他參數，避免吃掉權限模式
    assert command[command.index("--mcp-config") + 2] == "--strict-mcp-config"


def test_default_command_appends_persona(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("jarvis.brain.claude_code.shutil.which", lambda _name: "claude")
    command = default_command("auto")
    persona = Path(command[command.index("--append-system-prompt-file") + 1])
    # 工作資料夾是家目錄，路徑必須是絕對路徑才找得到
    assert persona.is_absolute()
    assert persona.read_text(encoding="utf-8").startswith("# JARVIS 人設")
    assert "--system-prompt" not in command


def test_default_command_without_persona_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("jarvis.brain.claude_code.shutil.which", lambda _name: "claude")
    monkeypatch.setattr("jarvis.brain.claude_code.PERSONA_FILE", tmp_path / "missing.md")
    with pytest.raises(BrainError, match="人設"):
        default_command()


def test_mcp_server_starts_from_other_directory(tmp_path: Path) -> None:
    """模擬 Claude Code 在家目錄啟動 server：要能 import jarvis 並列出工具。"""
    server = mcp_config()["mcpServers"]["jarvis"]
    script = textwrap.dedent(
        """
        import asyncio
        from jarvis.tools.server import server
        print([t.name for t in asyncio.run(server.list_tools())])
        """
    )
    out = subprocess.run(
        [server["command"], "-c", script],
        cwd=tmp_path,
        env={**os.environ, **server["env"]},
        capture_output=True,
        text=True,
        check=True,
    )
    assert "get_time" in out.stdout


def test_tool_search_disabled_in_process(fake_cli: list[str]) -> None:
    brain = ClaudeCodeBrain(command=fake_cli)
    [events] = asyncio.run(_run_turns(brain, "環境:ENABLE_TOOL_SEARCH"))
    assert events[-1] == TurnDone(result="false", is_error=False, duration_ms=None)


def test_settings_file_disables_synced_components() -> None:
    settings = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    assert settings["disableClaudeAiConnectors"] is True
    assert settings["syncClaudeAiPlugins"] is False
    assert settings["syncClaudeAiSkills"] is False
    assert not any(settings["enabledPlugins"].values())


def test_settings_register_delete_guard_hook(tmp_path: Path) -> None:
    """hook 指令要能在別的資料夾執行，看到刪除就回 ask（決定紀錄 007）。"""
    [entry, _, _] = claude_settings()["hooks"]["PreToolUse"]
    # Write 覆寫既有檔案也要詢問（決定紀錄 030）
    assert entry["matcher"] == "Bash|PowerShell|Write"
    [hook] = entry["hooks"]
    payload = {
        "tool_name": "PowerShell",
        "tool_input": {"command": "Remove-Item C:\temp\a.txt"},
        "cwd": str(tmp_path),
    }
    out = subprocess.run(
        hook["command"],
        shell=True,
        cwd=tmp_path,
        input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        capture_output=True,
        check=True,
    )
    result = json.loads(out.stdout)
    assert result["hookSpecificOutput"]["permissionDecision"] == "ask"


def test_settings_register_secret_guard_hook(tmp_path: Path) -> None:
    """hook 指令要能在別的資料夾執行，讀寫 .env 就回 deny（決定紀錄 016、027）。"""
    [_, entry, _] = claude_settings()["hooks"]["PreToolUse"]
    assert entry["matcher"] == "Read|Grep|Bash|PowerShell|Write|Edit"
    [hook] = entry["hooks"]
    payload = {"tool_name": "Read", "tool_input": {"file_path": "C:\\jarvis\\.env"}}
    out = subprocess.run(
        hook["command"],
        shell=True,
        cwd=tmp_path,
        input=json.dumps(payload).encode("utf-8"),
        capture_output=True,
        check=True,
    )
    result = json.loads(out.stdout)
    assert result["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_settings_register_action_guard_hook(tmp_path: Path) -> None:
    """hook 指令要能在別的資料夾執行，看到關機就回 ask（決定紀錄 017）。"""
    [_, _, entry] = claude_settings()["hooks"]["PreToolUse"]
    assert entry["matcher"] == "Bash|PowerShell"
    [hook] = entry["hooks"]
    payload = {"tool_name": "PowerShell", "tool_input": {"command": "shutdown /s /t 1800"}}
    out = subprocess.run(
        hook["command"],
        shell=True,
        cwd=tmp_path,
        input=json.dumps(payload).encode("utf-8"),
        capture_output=True,
        check=True,
    )
    result = json.loads(out.stdout)
    assert result["hookSpecificOutput"]["permissionDecision"] == "ask"


def test_memory_sent_on_first_turn_and_changes_only(fake_cli: list[str]) -> None:
    """長期記憶只在對話第一句、記憶變動、清空對話後附上；/clear 原樣送出（決定紀錄 021）。"""
    # 每輪讀一次記憶：/clear 不讀
    contexts = iter(["記憶一", "記憶一", "記憶二", None, None, None])
    brain = ClaudeCodeBrain(command=fake_cli, memory_context=lambda: next(contexts))

    async def scenario() -> list[str]:
        await brain.start()
        try:
            answers = [await _collect(brain, t) for t in ("一", "二", "三", "四", "五")]
            await brain.reset()
            answers.append(await _collect(brain, "六"))
        finally:
            await brain.close()
        return ["".join(e.text for e in a if isinstance(e, TextDelta)) for a in answers]

    assert asyncio.run(scenario()) == [
        "收到：記憶一\n\n使用者說：一",
        "收到：二",
        f"收到：{UPDATED_NOTE}\n記憶二\n\n使用者說：三",
        f"收到：{EMPTY_NOTE}\n\n使用者說：四",
        "收到：五",
        "收到：六",
    ]


def test_memory_context_reads_store(tmp_path: Path) -> None:
    db = tmp_path / "jarvis.db"
    read = store_context(db)
    assert read() is None
    MemoryStore(db).add("使用者喝咖啡不加糖")
    context = read()
    assert context is not None and "[1] 使用者喝咖啡不加糖" in context


def test_settings_ask_before_forget_and_disable_auto_memory() -> None:
    settings = claude_settings()
    assert settings["permissions"]["ask"] == [
        "mcp__jarvis__forget",
        "mcp__jarvis__save_skill",
        "mcp__jarvis__delete_skill",
        "mcp__jarvis__delete_conversations",
    ]
    assert settings["autoMemoryEnabled"] is False


def test_auto_memory_disabled_in_process(fake_cli: list[str]) -> None:
    brain = ClaudeCodeBrain(command=fake_cli)
    [events] = asyncio.run(_run_turns(brain, "環境:CLAUDE_CODE_DISABLE_AUTO_MEMORY"))
    assert events[-1] == TurnDone(result="1", is_error=False, duration_ms=None)


def test_builtin_agents_disabled_in_process(fake_cli: list[str]) -> None:
    brain = ClaudeCodeBrain(command=fake_cli)
    [events] = asyncio.run(_run_turns(brain, "環境:CLAUDE_AGENT_SDK_DISABLE_BUILTIN_AGENTS"))
    assert events[-1] == TurnDone(result="1", is_error=False, duration_ms=None)


def test_init_summary_lists_component_names() -> None:
    event = {
        "type": "system",
        "subtype": "init",
        "claude_code_version": "9.9.9",
        "permissionMode": "auto",
        "mcp_servers": [{"name": "claude.ai Gmail", "status": "needs-auth"}],
        "plugins": [{"name": "followups", "path": "x"}],
        "skills": ["design"],
        "tools": ["Bash", "Read"],
    }
    assert init_summary(event) == {
        "claude_code_version": "9.9.9",
        "permission_mode": "auto",
        "mcp_servers": ["claude.ai Gmail"],
        "plugins": ["followups"],
        "skills": ["design"],
        "agents": [],
        "tools": ["Bash", "Read"],
    }


def test_init_event_is_logged(fake_cli: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    logged: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        "jarvis.brain.claude_code.log_event", lambda name, **f: logged.append((name, f))
    )
    asyncio.run(_run_turns(ClaudeCodeBrain(command=fake_cli), "你好"))
    assert [name for name, _ in logged] == ["claude_init"]


def test_config_dir_passed_to_process(
    fake_cli: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "應該被覆蓋")
    brain = ClaudeCodeBrain(command=fake_cli, config_dir=tmp_path)
    [events] = asyncio.run(_run_turns(brain, "設定資料夾"))
    assert events[-1] == TurnDone(result=str(tmp_path), is_error=False, duration_ms=None)


def test_without_config_dir_inherits_env(
    fake_cli: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "從環境繼承")
    [events] = asyncio.run(_run_turns(ClaudeCodeBrain(command=fake_cli), "設定資料夾"))
    assert events[-1] == TurnDone(result="從環境繼承", is_error=False, duration_ms=None)


def test_missing_config_dir_raises(fake_cli: list[str], tmp_path: Path) -> None:
    brain = ClaudeCodeBrain(command=fake_cli, config_dir=tmp_path / "不存在")
    with pytest.raises(BrainError, match="設定資料夾不存在"):
        asyncio.run(brain.start())


def test_ask_before_start_raises() -> None:
    brain = ClaudeCodeBrain(command=["unused"])
    with pytest.raises(BrainError, match="尚未啟動"):
        asyncio.run(_collect(brain, "你好"))


def test_permission_allow_sends_original_input(fake_cli: list[str]) -> None:
    seen: list[PermissionRequest] = []

    async def allow(request: PermissionRequest) -> PermissionDecision:
        seen.append(request)
        return PermissionDecision(allow=True)

    reply = _permission_reply(fake_cli, "Bash", allow)
    assert seen == [
        PermissionRequest("Bash", {"command": "del x"}, title="要執行 Bash", reason="會刪除檔案")
    ]
    assert reply == {
        "type": "control_response",
        "response": {
            "subtype": "success",
            "request_id": "perm1",
            "response": {"behavior": "allow", "updatedInput": {"command": "del x"}},
        },
    }


def test_permission_deny_sends_message(fake_cli: list[str]) -> None:
    async def deny(_request: PermissionRequest) -> PermissionDecision:
        return PermissionDecision(allow=False, message="不要刪")

    reply = _permission_reply(fake_cli, "Bash", deny)
    assert reply["response"]["response"] == {"behavior": "deny", "message": "不要刪"}


def test_permission_without_handler_is_denied(fake_cli: list[str]) -> None:
    reply = _permission_reply(fake_cli, "Bash", None)
    assert reply["response"]["response"]["behavior"] == "deny"


def test_ask_user_question_answers_go_back(fake_cli: list[str]) -> None:
    async def answer(request: PermissionRequest) -> PermissionDecision:
        return decide_in_terminal(request, _scripted("2"))

    reply = _permission_reply(fake_cli, "AskUserQuestion", answer)
    updated = reply["response"]["response"]["updatedInput"]
    assert updated["answers"] == {"要哪個顏色？": "藍"}
    assert updated["questions"][0]["header"] == "顏色"


def test_terminal_question_free_text_and_multi_select() -> None:
    question = {
        "question": "哪些？",
        "header": "選擇",
        "options": [{"label": "甲"}, {"label": "乙"}],
        "multiSelect": True,
    }
    request = PermissionRequest("AskUserQuestion", {"questions": [question]})
    assert decide_in_terminal(request, _scripted("1, 2")).updated_input == {
        "questions": [question],
        "answers": {"哪些？": "甲, 乙"},
    }
    free = decide_in_terminal(request, _scripted("都不要"))
    assert free.updated_input is not None and free.updated_input["answers"] == {"哪些？": "都不要"}


def test_permission_reason_only_from_hook(fake_cli: list[str]) -> None:
    seen: list[PermissionRequest] = []

    async def deny(request: PermissionRequest) -> PermissionDecision:
        seen.append(request)
        return PermissionDecision(allow=False)

    # 假 CLI 對 Bash 以外的工具標成權限規則（rule）來的，不是 hook
    _permission_reply(fake_cli, "Write", deny)
    assert seen[0].reason is None


def test_terminal_permission_shows_reason(capsys: pytest.CaptureFixture[str]) -> None:
    request = PermissionRequest("Write", {"file_path": "a.txt"}, reason="會覆寫既有檔案（a.txt）")
    decide_in_terminal(request, _scripted("n"))
    assert "原因：會覆寫既有檔案（a.txt）" in capsys.readouterr().out


def test_terminal_permission_yes_and_no() -> None:
    request = PermissionRequest("Bash", {"command": "del x"})
    assert decide_in_terminal(request, _scripted("y")).allow
    assert decide_in_terminal(request, _scripted("Y ")).allow
    no = decide_in_terminal(request, _scripted("n"))
    assert not no.allow and no.message


async def _turns_with_reset(brain: ClaudeCodeBrain) -> tuple[list[object], list[object]]:
    await brain.start()
    try:
        before = await _collect(brain, "你好")
        await brain.reset()
        return before, await _collect(brain, "你好")
    finally:
        await brain.close()


def test_reset_clears_without_restart(fake_cli: list[str]) -> None:
    before, after = asyncio.run(_turns_with_reset(ClaudeCodeBrain(command=fake_cli)))
    assert before[-1] == TurnDone(result="第1輪 init=True", is_error=False, duration_ms=5)
    # 同一個 process 繼續回答（init 仍為 True），輪數從頭算代表收到了 /clear
    assert after[-1] == TurnDone(result="第1輪 init=True", is_error=False, duration_ms=5)


def test_reset_error_raises(fake_cli: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_CLEAR_FAIL", "1")
    with pytest.raises(BrainError, match="清空失敗"):
        asyncio.run(_turns_with_reset(ClaudeCodeBrain(command=fake_cli)))


def test_reset_reason_user_words_exact_match() -> None:
    for text in ("新任務", " 重新開始。", "New Task", "新任務！"):
        assert reset_reason(text, None, 1200) == "user"
    # 句子裡只是提到不算
    assert reset_reason("幫我記一個新任務", None, 1200) is None
    assert reset_reason("你好", None, 1200) is None


def test_reset_reason_idle() -> None:
    assert reset_reason("你好", None, 1200) is None
    assert reset_reason("你好", 1199, 1200) is None
    assert reset_reason("你好", 1200, 1200) == "idle"
    # 閒置又說新任務，只清空一次，算使用者要求
    assert reset_reason("新任務", 5000, 1200) == "user"


def test_mcp_config_passes_absolute_data_dir() -> None:
    # MCP server 的工作資料夾是家目錄，要拿到絕對路徑才會和主程式用同一個資料庫
    env = mcp_config()["mcpServers"]["jarvis"]["env"]
    assert Path(env["JARVIS_DATA_DIR"]).is_absolute()


def test_mcp_config_passes_claude_config_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # save_skill 要寫進常駐 Claude Code 讀 skill 的資料夾（決定紀錄 031）
    monkeypatch.setenv("JARVIS_CLAUDE_CONFIG_DIR", str(tmp_path))
    get_settings.cache_clear()
    try:
        env = mcp_config()["mcpServers"]["jarvis"]["env"]
    finally:
        get_settings.cache_clear()
    assert Path(env["JARVIS_CLAUDE_CONFIG_DIR"]) == tmp_path.resolve()
