"""Вход по ссылке на почту (magic link). Пароля нет.

1. POST /api/auth/request — человек вводит почту, на неё уходит одноразовая ссылка на 15 минут.
2. GET /api/auth/callback?token=… — переход по ссылке: ссылка гасится, создаётся сессия,
   в браузер ставится cookie (httpOnly, Secure, SameSite=Lax), человек возвращается в приложение.
В базе хранятся только хеши токенов: утечка базы не даёт войти ни по ссылке, ни по сессии.
"""

import re
import secrets
from typing import Annotated
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import Engine

from app.ai.service import DbLog, daily_limit
from app.api.deps import CurrentUser, current_user, engine
from app.config import get_settings
from app.repo import auth as repo
from app.services.mail import Mailer, MailError, get_mailer, login_mail

router = APIRouter(prefix="/api/auth", tags=["вход"])
Eng = Annotated[Engine, Depends(engine)]
User = Annotated[CurrentUser, Depends(current_user)]
MailerDep = Annotated[Mailer, Depends(get_mailer)]
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SENT = "Если адрес верный, письмо со ссылкой для входа уже в пути. Проверьте и папку «Спам»."


class EmailIn(BaseModel):
    email: str = Field(max_length=254)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if not EMAIL.match(v):
            raise ValueError("Похоже, в адресе опечатка")
        return v


class TokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class MeOut(BaseModel):
    id: str
    email: str | None
    display_name: str | None
    tz: str
    tier: str
    ai_requests_today: int = Field(description="Запросов к ИИ с начала суток (UTC)")
    ai_limit: int = Field(description="Дневной лимит запросов к ИИ на тарифе")


class MePatch(BaseModel):
    display_name: str | None = Field(None, max_length=60)
    tz: str | None = Field(None, description="Часовой пояс, например Europe/Berlin")

    @field_validator("tz")
    @classmethod
    def _tz(cls, v: str | None) -> str | None:
        if v is not None:
            try:
                ZoneInfo(v)
            except (ZoneInfoNotFoundError, ValueError) as e:
                raise ValueError("Неизвестный часовой пояс") from e
        return v


def _set_cookie(resp: Response, token: str) -> None:
    s = get_settings()
    resp.set_cookie(
        s.cookie_name,
        token,
        max_age=s.session_days * 86400,
        httponly=True,
        secure=s.cookie_secure,
        samesite="lax",
        path="/",
    )


def _login(eng: Engine, token: str) -> str | None:
    """Погасить ссылку и открыть сессию. Возвращает токен сессии или None."""
    with eng.begin() as c:
        uid = repo.use_link(c, token)
        if uid is None:
            return None
        session = secrets.token_urlsafe(32)
        repo.add_session(c, uid, session, get_settings().session_days)
    return session


@router.post("/request", status_code=status.HTTP_202_ACCEPTED)
def request_link(body: EmailIn, eng: Eng, mailer: MailerDep) -> dict:
    """Отправить ссылку для входа. Новый адрес — новый аккаунт. Ответ одинаковый для любого адреса."""
    s = get_settings()
    with eng.begin() as c:
        uid = repo.user_by_email(c, body.email, create=True)
        if repo.recent_links(c, uid) >= s.login_links_per_hour:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Слишком много писем. Попробуйте через час")
        token = secrets.token_urlsafe(32)
        repo.add_link(c, uid, token, s.login_link_minutes)
    link = f"{s.app_url.rstrip('/')}/api/auth/callback?{urlencode({'token': token})}"
    try:
        mailer.send(login_mail(body.email, link, s.login_link_minutes))
    except MailError as e:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Не получилось отправить письмо, попробуйте позже"
        ) from e
    return {"detail": SENT}


@router.get("/callback", include_in_schema=False)
def callback(token: str, eng: Eng) -> RedirectResponse:
    """Переход по ссылке из письма."""
    app = get_settings().app_url.rstrip("/") + "/"
    session = _login(eng, token) if 20 <= len(token) <= 200 else None
    if session is None:
        return RedirectResponse(app + "?login=expired", status.HTTP_303_SEE_OTHER)
    resp = RedirectResponse(app, status.HTTP_303_SEE_OTHER)
    _set_cookie(resp, session)
    return resp


@router.post("/verify", status_code=status.HTTP_204_NO_CONTENT)
def verify(body: TokenIn, eng: Eng, response: Response) -> Response:
    """То же, что переход по ссылке, но для приложения, которое само передаёт токен."""
    session = _login(eng, body.token)
    if session is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Ссылка устарела или уже использована. Запросите новую")
    response.status_code = status.HTTP_204_NO_CONTENT
    _set_cookie(response, session)
    return response


def _me(eng: Engine, user: CurrentUser) -> dict:
    with eng.connect() as c:
        m = repo.me(c, user.id)
    used = DbLog(eng).count_today(user.id)
    return {**m, "id": str(m["id"]), "ai_requests_today": used, "ai_limit": daily_limit(m["tier"])}


@router.get("/me", response_model=MeOut)
def me(user: User, eng: Eng) -> dict:
    return _me(eng, user)


@router.patch("/me", response_model=MeOut)
def patch_me(body: MePatch, user: User, eng: Eng) -> dict:
    with eng.begin() as c:
        repo.update_me(c, user.id, body.model_dump(exclude_unset=True))
    return _me(eng, user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, eng: Eng, response: Response) -> Response:
    name = get_settings().cookie_name
    session = request.cookies.get(name)
    if session:
        with eng.begin() as c:
            repo.drop_session(c, session)
    response.status_code = status.HTTP_204_NO_CONTENT
    response.delete_cookie(name, path="/")
    return response
