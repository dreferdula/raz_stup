"""Точка входа сервера «Ступени».

Запуск для разработки:  uvicorn app.main:app --reload
Документация API:        http://localhost:8000/docs
"""

from fastapi import FastAPI

from app.api import health
from app.config import get_settings


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(
        title="Ступени API",
        version=s.app_version,
        description="Цель → стратегии → этапы → задачи на каждый день.",
    )
    app.include_router(health.router)
    return app


app = create_app()
