from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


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


@lru_cache
def get_settings() -> Settings:
    return Settings()
