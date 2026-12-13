"""Настройки приложения. Читаются из переменных окружения или файла .env.

Ключ Claude API хранится как SecretStr: он не попадает в логи и repr().
"""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_version: str = "0.1.0"
    environment: str = "dev"

    anthropic_api_key: SecretStr = SecretStr("")
    model_main: str = "claude-sonnet-5-5"
    model_fast: str = "claude-haiku-5-5"

    database_url: str = "postgresql+psycopg://stupeni:stupeni@localhost:5432/stupeni"

    free_ai_requests_per_day: int = 30


@lru_cache
def get_settings() -> Settings:
    return Settings()
