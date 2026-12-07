from datetime import time
from pathlib import Path

import pytest

from jarvis.config import Settings


def _load(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, **env: str) -> Settings:
    for key in (
        "ANTHROPIC_API_KEY",
        "ELEVENLABS_API_KEY",
        "JARVIS_MODEL_MAIN",
        "JARVIS_MODEL_FAST",
        "JARVIS_CLAUDE_CONFIG_DIR",
        "JARVIS_IDLE_RESET_MINUTES",
        "JARVIS_BRIEFING_TIME",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    # 切到空的暫存目錄，讓 Settings 找不到本機 .env，避免測試結果受個人設定影響
    monkeypatch.chdir(tmp_path)
    return Settings()


def test_defaults_without_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    settings = _load(monkeypatch, tmp_path)
    assert settings.anthropic_api_key is None
    assert settings.main_model == "claude-sonnet-5-5"
    assert settings.fast_model == "claude-haiku-5-5"
    assert settings.claude_config_dir is None
    assert settings.idle_reset_minutes == 20
    assert settings.briefing_time == time(8, 0)


def test_reads_briefing_time(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    settings = _load(monkeypatch, tmp_path, JARVIS_BRIEFING_TIME="07:30")
    assert settings.briefing_time == time(7, 30)


def test_reads_claude_config_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    settings = _load(monkeypatch, tmp_path, JARVIS_CLAUDE_CONFIG_DIR=r"C:\x\.claude-jarvis")
    assert settings.claude_config_dir == Path(r"C:\x\.claude-jarvis")


def test_reads_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    settings = _load(
        monkeypatch,
        tmp_path,
        ANTHROPIC_API_KEY="sk-test-123",
        JARVIS_MODEL_MAIN="main-x",
        JARVIS_MODEL_FAST="fast-y",
    )
    assert settings.anthropic_api_key is not None
    assert settings.anthropic_api_key.get_secret_value() == "sk-test-123"
    assert settings.main_model == "main-x"
    assert settings.fast_model == "fast-y"


def test_secret_not_in_repr(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    settings = _load(monkeypatch, tmp_path, ANTHROPIC_API_KEY="sk-test-123")
    assert "sk-test-123" not in repr(settings)
    assert "sk-test-123" not in str(settings)
