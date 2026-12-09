from datetime import time
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# repo 根目錄的 .env；MCP server 的工作資料夾是家目錄，要用絕對路徑才讀得到
REPO_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class Settings(BaseSettings):
    """全域設定，從環境變數與 `.env` 讀取（欄位對應 `.env.example`）。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    anthropic_api_key: SecretStr | None = None
    elevenlabs_api_key: SecretStr | None = None

    # 欄位名避開 pydantic 保留的 model_ 前綴，環境變數名稱維持 JARVIS_MODEL_*
    main_model: str = Field(default="claude-sonnet-5-5", validation_alias="JARVIS_MODEL_MAIN")
    fast_model: str = Field(default="claude-haiku-5-5", validation_alias="JARVIS_MODEL_FAST")

    # 常駐 Claude Code 的工作資料夾；預設家目錄，避免讀到 jarvis repo 自己的 CLAUDE.md
    claude_workdir: Path = Field(
        default_factory=Path.home, validation_alias="JARVIS_CLAUDE_WORKDIR"
    )
    # 常駐 Claude Code 的設定資料夾（傳給它的 CLAUDE_CONFIG_DIR），用來指定登入的帳號；
    # 不設定就沿用目前環境，也就是預設的 ~/.claude
    claude_config_dir: Path | None = Field(
        default=None, validation_alias="JARVIS_CLAUDE_CONFIG_DIR"
    )
    # 閒置超過這麼多分鐘，下次開口前先清空對話（決定紀錄 003「上下文管理」）
    idle_reset_minutes: float = Field(
        default=20, gt=0, validation_alias="JARVIS_IDLE_RESET_MINUTES"
    )
    # 結構化 JSON 日誌的資料夾（相對路徑以啟動時的目前資料夾為準）
    log_dir: Path = Field(default=Path("logs"), validation_alias="JARVIS_LOG_DIR")
    # 本機資料（提醒等）的資料夾；相對路徑以啟動時的目前資料夾為準
    data_dir: Path = Field(default=Path("data"), validation_alias="JARVIS_DATA_DIR")
    # 早安簡報的時間（本機時間，週一到週五送出），決定紀錄 012
    briefing_time: time = Field(default=time(8, 0), validation_alias="JARVIS_BRIEFING_TIME")
    # Claude Code 的權限模式（manual、auto 等）；不設定就用 Claude Code 的預設
    claude_permission_mode: str | None = Field(
        default=None, validation_alias="JARVIS_CLAUDE_PERMISSION_MODE"
    )
    # 常駐 Claude Code 可用的內建工具（傳給 --tools，逗號分隔；default 為全部），
    # JARVIS 的 MCP 工具不受影響（決定紀錄 028）。不開放給設定頁與 update_setting 修改，
    # 避免模型替自己開權限；改了要重啟 JARVIS 才生效
    claude_tools: str = Field(
        default="AskUserQuestion,Bash,PowerShell,Read,Write,Edit,Glob,Grep,WebFetch,WebSearch,Skill",
        min_length=1,
        validation_alias="JARVIS_CLAUDE_TOOLS",
    )
    # 中央氣象署開放資料的授權碼（決定紀錄 009）
    cwa_api_key: SecretStr | None = Field(default=None, validation_alias="JARVIS_CWA_API_KEY")
    # 查天氣沒指定地點時用的縣市
    home_location: str = Field(default="臺北市", validation_alias="JARVIS_HOME_LOCATION")
    # 要讀的 Google 日曆（決定紀錄 022）；primary 是登入帳號的主要日曆
    google_calendar_id: str = Field(default="primary", validation_alias="JARVIS_GOOGLE_CALENDAR_ID")
    # 行程開始前幾分鐘提醒（決定紀錄 024）
    meeting_remind_minutes: float = Field(
        default=10, gt=0, validation_alias="JARVIS_MEETING_REMIND_MINUTES"
    )
    # 對話紀錄保留幾天，過期的每輪存檔時順便刪掉（決定紀錄 033）
    conversation_keep_days: float = Field(
        default=365, gt=0, validation_alias="JARVIS_CONVERSATION_KEEP_DAYS"
    )

    @property
    def claude_skills_dir(self) -> Path:
        """常駐 Claude Code 讀 skill 的資料夾，JARVIS 記下的做法存在這裡（決定紀錄 031）。"""
        return (self.claude_config_dir or Path.home() / ".claude") / "skills"


class _RepoSettings(Settings):
    model_config = SettingsConfigDict(env_file=REPO_ENV_FILE)


def repo_settings() -> Settings:
    """不論目前資料夾在哪，都讀 repo 根目錄的 .env（給工作資料夾是家目錄的 MCP server 用）。"""
    return _RepoSettings()


@lru_cache
def get_settings() -> Settings:
    return Settings()
