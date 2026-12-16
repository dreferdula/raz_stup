"""Точка входа сервера «Ступени».

Запуск для разработки:  uvicorn app.main:app --reload
Документация API:        http://localhost:8000/docs
"""

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import anyio.to_thread
from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse

from app.ai.llm import AIUnavailable
from app.ai.service import AIBadOutput, AILimitExceeded
from app.api import auth, feedback, game, goals, health, plan, profile
from app.config import get_settings
from app.observability import RequestLog, configure_logging, init_sentry
from app.security import SecurityHeaders


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    anyio.to_thread.current_default_thread_limiter().total_tokens = s.threadpool_size
    if s.environment != "test":  # в тестах логами управляет pytest
        configure_logging(s.log_format, s.log_level)
    yield


def create_app() -> FastAPI:
    s = get_settings()
    init_sentry(s.sentry_dsn.get_secret_value(), s.environment, s.app_version)
    app = FastAPI(
        lifespan=lifespan,
        title="Ступени API",
        version=s.app_version,
        description="Цель → стратегии → этапы → задачи на каждый день.",
    )
    app.add_middleware(SecurityHeaders, production=s.environment == "production", index_path=frontend_index)
    app.add_middleware(RequestLog)
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(goals.router)
    app.include_router(plan.router)
    app.include_router(profile.router)
    app.include_router(game.router)
    app.include_router(feedback.router)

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

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        """Интерфейс. Собранная версия без промптов (frontend/dist), если она есть, иначе исходник."""
        return FileResponse(frontend_index(), headers={"Cache-Control": "no-cache"})

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> Response:
        return Response(status_code=204)

    return app


def frontend_index() -> Path:
    root = Path(get_settings().frontend_dir)
    built = root / "dist" / "index.html"
    return built if built.exists() else root / "index.html"


app = create_app()
