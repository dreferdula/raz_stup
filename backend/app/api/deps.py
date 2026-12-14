"""Общие зависимости эндпоинтов."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import Engine, text

from app.config import get_settings
from app.db import get_engine


def engine() -> Engine:
    return get_engine()


@dataclass
class CurrentUser:
    id: UUID
    tier: str


def current_user(
    eng: Annotated[Engine, Depends(engine)],
    x_user_id: Annotated[UUID | None, Header(include_in_schema=False)] = None,
) -> CurrentUser:
    """ВРЕМЕННО, до задачи #3 (вход по ссылке): пользователь берётся из заголовка X-User-Id.

    Работает только в окружениях dev и test. В production этот путь закрыт: всегда 401,
    пока не появится настоящая сессия в httpOnly cookie.
    """
    if get_settings().environment not in ("dev", "test") or x_user_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Нужно войти")
    with eng.connect() as c:
        tier = c.execute(text("SELECT tier::text FROM users WHERE id = :u"), {"u": x_user_id}).scalar()
    if tier is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Нужно войти")
    return CurrentUser(x_user_id, tier)


def user_today(eng: Engine, user: CurrentUser) -> date:
    """Сегодняшняя дата в часовом поясе пользователя."""
    with eng.connect() as c:
        tz = c.execute(text("SELECT tz FROM users WHERE id = :u"), {"u": user.id}).scalar() or "UTC"
    try:
        return datetime.now(ZoneInfo(tz)).date()
    except Exception:
        return datetime.now(ZoneInfo("UTC")).date()
