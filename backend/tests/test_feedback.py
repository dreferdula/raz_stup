"""Задача #26: обратная связь — сохраняется в базе и приходит автору письмом."""

import pytest
from sqlalchemy import text

from app.api.feedback import mailer_or_none
from app.services.mail import MailError, MemoryMailer, feedback_mail
from tests.test_plan_api import env  # noqa: F401  (фикстура)

pytestmark = pytest.mark.db


@pytest.fixture
def author(settings_env):
    """Почта автора для отзывов; настройки откатываются после теста."""

    def apply(to="author@example.com"):
        settings_env(FEEDBACK_TO=to)

    return apply


def with_mailer(env, mailer):  # noqa: F811
    env["app"].dependency_overrides[mailer_or_none] = lambda: mailer
    return mailer


def rows(db):
    with db.connect() as c:
        return c.execute(text("SELECT user_id, kind, text, emailed FROM feedback ORDER BY id")).all()


def test_feedback_saved_and_emailed_to_author(env, author):  # noqa: F811
    author()
    mailer = with_mailer(env, MemoryMailer())
    msg = "  Не открывается план <script>alert(1)</script>  "
    r = env["c"].post("/api/feedback", json={"kind": "bug", "text": msg})
    assert r.status_code == 201 and r.json()["emailed"] is True
    [row] = rows(env["db"])
    assert row.user_id == env["uid"] and row.kind == "bug" and row.emailed is True
    assert row.text == msg.strip()  # в базе — как написал человек, без пробелов по краям

    [mail] = mailer.sent
    assert mail.to == "author@example.com" and mail.reply_to == "a@x.io"
    assert "ошибка" in mail.subject and "a@x.io" in mail.text and "Не открывается план" in mail.text
    assert "<script>" not in mail.html and "&lt;script&gt;" in mail.html  # в HTML письма текст экранирован


def test_feedback_kept_when_mail_fails(env, author):  # noqa: F811
    author()

    class Broken:
        def send(self, mail):
            raise MailError("Resend недоступен")

    with_mailer(env, Broken())
    r = env["c"].post("/api/feedback", json={"text": "Идея: тёмная тема"})
    assert r.status_code == 201 and r.json()["emailed"] is False
    [row] = rows(env["db"])
    assert row.kind == "other" and row.emailed is False


def test_feedback_without_author_address_only_saved(env, author):  # noqa: F811
    author("")
    mailer = with_mailer(env, MemoryMailer())
    r = env["c"].post("/api/feedback", json={"kind": "idea", "text": "Экспорт в календарь"})
    assert r.json()["emailed"] is False
    assert mailer.sent == [] and len(rows(env["db"])) == 1


@pytest.mark.parametrize(
    "body",
    [{"text": "   "}, {"text": ""}, {"text": "x" * 2001}, {"kind": "spam", "text": "привет"}, {}],
)
def test_feedback_validation(env, body):  # noqa: F811
    with_mailer(env, MemoryMailer())
    assert env["c"].post("/api/feedback", json=body).status_code == 422
    assert rows(env["db"]) == []


def test_feedback_rate_limit(env):  # noqa: F811
    from app.config import get_settings

    with_mailer(env, MemoryMailer())
    for i in range(get_settings().feedback_per_hour):
        assert env["c"].post("/api/feedback", json={"text": f"отзыв {i}"}).status_code == 201
    r = env["c"].post("/api/feedback", json={"text": "ещё один"})
    assert r.status_code == 429
    # лимит у каждого свой
    env["c"].headers["X-User-Id"] = str(env["other"])
    assert env["c"].post("/api/feedback", json={"text": "от другого"}).status_code == 201


def test_feedback_requires_login(env):  # noqa: F811
    del env["c"].headers["X-User-Id"]
    assert env["c"].post("/api/feedback", json={"text": "аноним"}).status_code == 401


def test_feedback_mail_escapes_everything():
    m = feedback_mail("a@b.c", '"><img src=x>@evil', "idea", "строка 1\n<b>строка 2</b>", 7)
    assert "<img" not in m.html and "<b>" not in m.html and "строка 1<br>&lt;b&gt;" in m.html
    assert "№7" in m.text and m.reply_to == '"><img src=x>@evil'
