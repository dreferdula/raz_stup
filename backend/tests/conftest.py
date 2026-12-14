import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine

from app import db
from app.config import get_settings

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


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


@pytest.fixture
def migrated(pg_url, settings_env):
    """Пустая база со схемой из миграций; после теста схема откатывается."""
    settings_env(DATABASE_URL=pg_url)
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_INI.parent / "migrations"))
    command.upgrade(cfg, "head")
    engine = create_engine(pg_url)
    yield engine
    engine.dispose()
    command.downgrade(cfg, "base")
