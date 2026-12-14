"""Общие зависимости эндпоинтов."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import Engine, text

from app.config import get_settings
from app.db import get_engine
from app.repo.auth import session_user


def engine() -> Engine:
    return get_engine()


@dataclass
class CurrentUser:
    id: UUID
    tier: str


def current_user(
    request: Request,
    eng: Annotated[Engine, Depends(engine)],
    x_user_id: Annotated[UUID | None, Header(include_in_schema=False)] = None,
) -> CurrentUser:
    """Пользователь по cookie сессии (задача #3).

    Заголовок X-User-Id оставлен только для окружений dev и test: на нём построены тесты API.
    В production он игнорируется, без сессии всегда 401.
    """
    s = get_settings()
    token = request.cookies.get(s.cookie_name)
    if token:
        with eng.begin() as c:
            found = session_user(c, token)
        if found:
            return CurrentUser(*found)
    if s.environment in ("dev", "test") and x_user_id is not None:
        with eng.connect() as c:
            tier = c.execute(text("SELECT tier::text FROM users WHERE id = :u"), {"u": x_user_id}).scalar()
        if tier is not None:
            return CurrentUser(x_user_id, tier)
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Нужно войти")


def user_today(eng: Engine, user: CurrentUser) -> date:
    """Сегодняшняя дата в часовом поясе пользователя."""
    with eng.connect() as c:
        tz = c.execute(text("SELECT tz FROM users WHERE id = :u"), {"u": user.id}).scalar() or "UTC"
    try:
        return datetime.now(ZoneInfo(tz)).date()
    except Exception:
        return datetime.now(ZoneInfo("UTC")).date()
