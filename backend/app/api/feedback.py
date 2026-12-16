"""Обратная связь из приложения (задача #26).

POST /api/feedback — отзыв сохраняется в базе и, если задан FEEDBACK_TO, уходит письмом автору.
Ответить можно прямо на письмо: в нём reply_to — почта пользователя.
Если письмо не ушло, отзыв всё равно сохранён (emailed = false): сообщение человека не теряется.
Не больше FEEDBACK_PER_HOUR отзывов в час от одного человека — защита от спама.
"""

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import Engine, text

from app.api.deps import CurrentUser, current_user, engine
from app.config import get_settings
from app.services.mail import Mailer, MailError, feedback_mail, get_mailer

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["обратная связь"])

Eng = Annotated[Engine, Depends(engine)]
User = Annotated[CurrentUser, Depends(current_user)]


def mailer_or_none() -> Mailer | None:
    try:
        return get_mailer()
    except MailError:
        return None


MailerDep = Annotated[Mailer | None, Depends(mailer_or_none)]


class FeedbackIn(BaseModel):
    kind: Literal["bug", "idea", "other"] = "other"
    text: str = Field(max_length=2000)

    @field_validator("text")
    @classmethod
    def not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Напишите хотя бы пару слов")
        return v


class FeedbackOut(BaseModel):
    id: int
    emailed: bool


@router.post("/feedback", status_code=status.HTTP_201_CREATED)
def send_feedback(body: FeedbackIn, user: User, eng: Eng, mailer: MailerDep) -> FeedbackOut:
    s = get_settings()
    with eng.begin() as c:
        recent = c.execute(
            text("SELECT count(*) FROM feedback WHERE user_id = :u AND created_at > now() - interval '1 hour'"),
            {"u": user.id},
        ).scalar()
        if recent >= s.feedback_per_hour:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Слишком много сообщений. Попробуйте через час")
        fid = c.execute(
            text("INSERT INTO feedback (user_id, kind, text) VALUES (:u, :k, :t) RETURNING id"),
            {"u": user.id, "k": body.kind, "t": body.text},
        ).scalar()
        email = c.execute(text("SELECT email FROM users WHERE id = :u"), {"u": user.id}).scalar()

    emailed = False
    if s.feedback_to and mailer is not None:
        try:
            mailer.send(feedback_mail(s.feedback_to, email or "без почты", body.kind, body.text, fid))
            emailed = True
        except MailError:
            log.exception("письмо с отзывом не отправлено", extra={"feedback_id": fid})
    if emailed:
        with eng.begin() as c:
            c.execute(text("UPDATE feedback SET emailed = true WHERE id = :id"), {"id": fid})
    log.info("feedback", extra={"feedback_id": fid, "kind": body.kind, "emailed": emailed})
    return FeedbackOut(id=fid, emailed=emailed)
