"""Отправка писем. ResendMailer — настоящая отправка через Resend API,
ConsoleMailer — печать ссылки в лог для разработки, MemoryMailer — для тестов.
"""

import html
import logging
from dataclasses import dataclass
from typing import Protocol

import httpx

from app.config import get_settings

log = logging.getLogger(__name__)


class MailError(Exception):
    pass


@dataclass
class Mail:
    to: str
    subject: str
    html: str
    text: str
    reply_to: str | None = None


class Mailer(Protocol):
    def send(self, mail: Mail) -> None: ...


class ResendMailer:
    URL = "https://api.resend.com/emails"

    def __init__(self, api_key: str, sender: str, client: httpx.Client | None = None):
        self.api_key, self.sender = api_key, sender
        self.client = client or httpx.Client(timeout=10)

    def send(self, mail: Mail) -> None:
        try:
            r = self.client.post(
                self.URL,
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "from": self.sender,
                    "to": [mail.to],
                    "subject": mail.subject,
                    "html": mail.html,
                    "text": mail.text,
                    **({"reply_to": mail.reply_to} if mail.reply_to else {}),
                },
            )
        except httpx.HTTPError as e:
            raise MailError(type(e).__name__) from e
        if r.status_code >= 300:
            # тело ответа Resend объясняет причину (не подтверждён домен, превышен лимит) — в лог, не клиенту
            log.error("Resend %s: %s", r.status_code, r.text[:300])
            raise MailError(f"Resend {r.status_code}")


class ConsoleMailer:
    def send(self, mail: Mail) -> None:
        log.warning("ПИСЬМО (разработка, не отправлено) для %s: %s\n%s", mail.to, mail.subject, mail.text)


class MemoryMailer:
    def __init__(self):
        self.sent: list[Mail] = []

    def send(self, mail: Mail) -> None:
        self.sent.append(mail)


def get_mailer() -> Mailer:
    s = get_settings()
    key = s.resend_api_key.get_secret_value()
    if key:
        return ResendMailer(key, s.mail_from)
    if s.environment in ("dev", "test"):
        return ConsoleMailer()
    raise MailError("RESEND_API_KEY не задан")


def login_mail(to: str, link: str, minutes: int) -> Mail:
    text = (
        f"Здравствуйте!\n\nЧтобы войти в «Ступени», откройте ссылку:\n{link}\n\n"
        f"Ссылка работает {minutes} минут и только один раз.\n"
        "Если вы не пытались войти, просто проигнорируйте это письмо."
    )
    html = f"""<div style="font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:480px;margin:0 auto;
padding:32px 24px;color:#1b1d2b">
<p style="font-size:14px;color:#6b7080;margin:0 0 24px">Ступени</p>
<h1 style="font-size:24px;margin:0 0 12px">Вход в «Ступени»</h1>
<p style="font-size:16px;line-height:1.5;margin:0 0 24px">Нажмите кнопку, чтобы войти. Пароль не нужен.</p>
<a href="{link}" style="display:inline-block;background:#4f46e5;color:#fff;text-decoration:none;font-weight:600;
padding:14px 24px;border-radius:12px;font-size:16px">Войти</a>
<p style="font-size:14px;line-height:1.5;color:#6b7080;margin:24px 0 0">Ссылка работает {minutes} минут и только
один раз. Если вы не пытались войти, просто проигнорируйте это письмо.</p></div>"""
    return Mail(to, "Вход в «Ступени»", html, text)


FEEDBACK_KINDS = {"bug": "ошибка", "idea": "идея", "other": "другое"}


def feedback_mail(to: str, from_email: str, kind: str, message: str, feedback_id: int) -> Mail:
    """Письмо автору с отзывом. Текст отзыва экранируется: это ввод пользователя, а письмо — HTML."""
    label = FEEDBACK_KINDS.get(kind, kind)
    text = f"Отзыв №{feedback_id} ({label}) от {from_email}\n\n{message}\n\nОтветить можно прямо на это письмо."
    body = html.escape(message).replace("\n", "<br>")
    html_part = f"""<div style="font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:560px;
padding:24px;color:#1b1d2b"><p style="font-size:14px;color:#6b7080;margin:0 0 12px">Ступени · отзыв №{feedback_id}
· {html.escape(label)} · {html.escape(from_email)}</p>
<p style="font-size:16px;line-height:1.5;margin:0">{body}</p></div>"""
    return Mail(to, f"Ступени: {label} от пользователя", html_part, text, reply_to=from_email)
