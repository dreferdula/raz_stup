import os

import pytest

from app import db
from app.config import get_settings


def _reset_caches() -> None:
    get_settings.cache_clear()
    db.get_engine.cache_clear()


@pytest.fixture
def settings_env(monkeypatch):
    """Подменить переменные окружения и пересоздать настройки и подключение."""

    def apply(**env: str) -> None:
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        _reset_caches()

    yield apply
    _reset_caches()


@pytest.fixture
def pg_url() -> str:
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL не задан — тесты с PostgreSQL пропущены")
    return url
