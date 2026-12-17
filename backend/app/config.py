"""Настройки приложения. Читаются из переменных окружения или файла .env.

Ключ Claude API хранится как SecretStr: он не попадает в логи и repr().
"""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_version: str = "0.1.0"
    environment: str = "dev"

    anthropic_api_key: SecretStr = SecretStr("")
    model_main: str = "claude-sonnet-5-5"
    model_fast: str = "claude-haiku-5-5"
    # для опытов: уровень размышлений для всех агентов (low | medium | high | xhigh | max). Пусто — у каждого
    # агента свой (agents.py). Размышления входят в output_tokens и во время ответа.
    ai_effort: str = ""

    database_url: str = "postgresql+psycopg://stupeni:stupeni@localhost:5432/stupeni"

    free_ai_requests_per_day: int = 30
    pro_ai_requests_per_day: int = 300  # защита от злоупотреблений и ошибок в коде, а не продуктовый лимит

    # вход по ссылке на почту
    app_url: str = "http://localhost:8000"  # куда вернуть человека после входа
    resend_api_key: SecretStr = SecretStr("")
    mail_from: str = "Ступени <onboarding@resend.dev>"
    login_link_minutes: int = 15
    login_links_per_hour: int = 5
    session_days: int = 30
    cookie_name: str = "stupeni_session"

    frontend_dir: str = str(Path(__file__).resolve().parents[2] / "frontend")

    # Потоки для синхронных эндпоинтов. Запрос к ИИ держит поток 10–60 с, но не держит соединение с базой,
    # поэтому потоков нужно намного больше, чем 40 по умолчанию: иначе ожидание ИИ блокирует весь сервер
    # (нагрузочный тест, docs/load-test.md).
    threadpool_size: int = 200

    # наблюдение (задача #24): ошибки — в Sentry, если задан DSN; логи — JSON в stdout
    sentry_dsn: SecretStr = SecretStr("")
    log_format: str = "json"  # json | text
    log_level: str = "INFO"
    # обратная связь (задача #26): куда присылать письма с отзывами; пусто — только сохранять в базе
    feedback_to: str = ""
    feedback_per_hour: int = 5

    @property
    def cookie_secure(self) -> bool:
        return self.environment not in ("dev", "test")


@lru_cache
def get_settings() -> Settings:
    return Settings()
