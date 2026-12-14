"""Точка входа сервера «Ступени».

Запуск для разработки:  uvicorn app.main:app --reload
Документация API:        http://localhost:8000/docs
"""

from datetime import UTC, datetime, timedelta

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.ai.llm import AIUnavailable
from app.ai.service import AIBadOutput, AILimitExceeded
from app.api import auth, game, goals, health, plan, profile
from app.config import get_settings


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(
        title="Ступени API",
        version=s.app_version,
        description="Цель → стратегии → этапы → задачи на каждый день.",
    )
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(goals.router)
    app.include_router(plan.router)
    app.include_router(profile.router)
    app.include_router(game.router)

    @app.exception_handler(AIUnavailable)
    def ai_unavailable(_: Request, exc: AIUnavailable) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": "ИИ временно недоступен, попробуйте через минуту"})

    @app.exception_handler(AILimitExceeded)
    def ai_limit(_: Request, exc: AILimitExceeded) -> JSONResponse:
        now = datetime.now(UTC)
        reset = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        text = (
            f"На сегодня запросы к ИИ закончились: бесплатно доступно {exc.limit} в день. "
            "Завтра лимит обновится, а план и отметки работают и без ИИ."
            if exc.tier != "pro"
            else f"Сегодня уже {exc.limit} запросов к ИИ — это наш защитный предел. Завтра он обновится."
        )
        return JSONResponse(
            status_code=429,
            content={"detail": text, "limit": exc.limit, "reset_at": reset.isoformat()},
            headers={"Retry-After": str(int((reset - now).total_seconds()))},
        )

    @app.exception_handler(AIBadOutput)
    def ai_bad_output(_: Request, exc: AIBadOutput) -> JSONResponse:
        return JSONResponse(status_code=502, content={"detail": "ИИ ответил некорректно, попробуйте ещё раз"})

    return app


app = create_app()
