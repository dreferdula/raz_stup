"""Задача #3: вход по ссылке на почту."""

import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.main import create_app
from app.services.mail import ConsoleMailer, Mail, MailError, MemoryMailer, ResendMailer, get_mailer, login_mail

# --- письма ----------------------------------------------------------------------------------


def test_resend_request_shape():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"], seen["auth"], seen["body"] = str(req.url), req.headers["authorization"], json.loads(req.content)
        return httpx.Response(200, json={"id": "abc"})

    m = ResendMailer("re_test", "Ступени <hi@stupeni.app>", httpx.Client(transport=httpx.MockTransport(handler)))
    m.send(Mail("a@x.io", "Тема", "<b>hi</b>", "hi"))
    assert seen["url"] == "https://api.resend.com/emails" and seen["auth"] == "Bearer re_test"
    assert seen["body"] == {
        "from": "Ступени <hi@stupeni.app>",
        "to": ["a@x.io"],
        "subject": "Тема",
        "html": "<b>hi</b>",
        "text": "hi",
    }


@pytest.mark.parametrize(
    "answer", [httpx.Response(403, json={"message": "domain not verified"}), httpx.ConnectError("x")]
)
def test_resend_errors(answer):
    def handler(req):
        if isinstance(answer, Exception):
            raise answer
        return answer

    m = ResendMailer("re_test", "x", httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(MailError):
        m.send(Mail("a@x.io", "s", "h", "t"))


def test_get_mailer_choice(settings_env):
    settings_env(RESEND_API_KEY="re_x", ENVIRONMENT="production")
    assert isinstance(get_mailer(), ResendMailer)
    settings_env(RESEND_API_KEY="", ENVIRONMENT="dev")
    assert isinstance(get_mailer(), ConsoleMailer)
    settings_env(RESEND_API_KEY="", ENVIRONMENT="production")
    with pytest.raises(MailError):
        get_mailer()


def test_login_mail_text():
    m = login_mail("a@x.io", "https://app/api/auth/callback?token=T", 15)
    assert (
        "https://app/api/auth/callback?token=T" in m.text and 'href="https://app/api/auth/callback?token=T"' in m.html
    )
    assert "15 минут" in m.text and "проигнорируйте" in m.text


# --- вход через API --------------------------------------------------------------------------


@pytest.fixture
def env(migrated, pg_url, settings_env):
    settings_env(DATABASE_URL=pg_url, ENVIRONMENT="test", APP_URL="https://stupeni.app")
    mailer = MemoryMailer()
    app = create_app()
    app.dependency_overrides[get_mailer] = lambda: mailer
    return {"db": migrated, "mail": mailer, "c": TestClient(app, follow_redirects=False), "app": app}


def token_from(mail) -> str:
    link = next(w for w in mail.text.split() if w.startswith("https://"))
    assert link.startswith("https://stupeni.app/api/auth/callback?")
    return parse_qs(urlparse(link).query)["token"][0]


def ask(env, email="Andrey@Example.com"):
    r = env["c"].post("/api/auth/request", json={"email": email})
    assert r.status_code == 202, r.text
    return token_from(env["mail"].sent[-1])


@pytest.mark.db
def test_request_creates_user_and_sends_link(env):
    token = ask(env)
    assert env["mail"].sent[0].to == "andrey@example.com"
    with env["db"].connect() as c:
        assert c.execute(text("SELECT email FROM users")).scalar() == "andrey@example.com"
        stored = c.execute(text("SELECT token_hash FROM login_tokens")).scalar()
    assert stored != token and len(stored) == 64  # в базе только хеш
    ask(env, "andrey@example.com")
    with env["db"].connect() as c:
        assert c.execute(text("SELECT count(*) FROM users")).scalar() == 1


@pytest.mark.db
@pytest.mark.parametrize("bad", ["", "без собаки", "a@b", "a b@c.de"])
def test_bad_email(env, bad):
    assert env["c"].post("/api/auth/request", json={"email": bad}).status_code == 422


@pytest.mark.db
def test_link_limit_per_hour(env):
    for _ in range(5):
        ask(env)
    r = env["c"].post("/api/auth/request", json={"email": "andrey@example.com"})
    assert r.status_code == 429


@pytest.mark.db
def test_mail_failure_is_503(env):
    class Broken:
        def send(self, mail):
            raise MailError("Resend 403")

    env["app"].dependency_overrides[get_mailer] = lambda: Broken()
    r = env["c"].post("/api/auth/request", json={"email": "a@x.io"})
    assert r.status_code == 503 and "403" not in r.text


@pytest.mark.db
def test_callback_logs_in_once(env):
    token, c = ask(env), env["c"]
    r = c.get("/api/auth/callback", params={"token": token})
    assert r.status_code == 303 and r.headers["location"] == "https://stupeni.app/"
    cookie = r.headers["set-cookie"]
    assert "stupeni_session=" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie
    me = c.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["email"] == "andrey@example.com" and me.json()["tier"] == "free"
    c.cookies.clear()
    again = c.get("/api/auth/callback", params={"token": token})
    assert again.headers["location"] == "https://stupeni.app/?login=expired" and "set-cookie" not in again.headers


@pytest.mark.db
def test_expired_link(env):
    token = ask(env)
    with env["db"].begin() as c:
        c.execute(text("UPDATE login_tokens SET expires_at = now() - interval '1 minute'"))
    r = env["c"].get("/api/auth/callback", params={"token": token})
    assert r.headers["location"].endswith("?login=expired")
    assert env["c"].post("/api/auth/verify", json={"token": token}).status_code == 400


@pytest.mark.db
def test_verify_and_logout(env):
    token, c = ask(env), env["c"]
    assert c.post("/api/auth/verify", json={"token": token}).status_code == 204
    assert c.get("/api/goals").status_code == 200  # сессия открывает API
    assert c.post("/api/auth/logout").status_code == 204
    with env["db"].connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM sessions")).scalar() == 0
    c.cookies.clear()
    assert c.get("/api/auth/me").status_code == 401


@pytest.mark.db
def test_expired_session(env):
    token, c = ask(env), env["c"]
    c.get("/api/auth/callback", params={"token": token})
    with env["db"].begin() as conn:
        conn.execute(text("UPDATE sessions SET expires_at = now() - interval '1 second'"))
    assert c.get("/api/auth/me").status_code == 401


@pytest.mark.db
def test_production_cookie_secure_and_dev_header_ignored(env, settings_env, pg_url):
    settings_env(DATABASE_URL=pg_url, ENVIRONMENT="production", APP_URL="https://stupeni.app")
    c = TestClient(env["app"], base_url="https://testserver", follow_redirects=False)
    c.post("/api/auth/request", json={"email": "p@x.io"})
    token = token_from(env["mail"].sent[-1])
    r = c.get("/api/auth/callback", params={"token": token})
    assert "Secure" in r.headers["set-cookie"]
    uid = c.get("/api/auth/me").json()["id"]
    c.cookies.clear()
    assert c.get("/api/auth/me", headers={"X-User-Id": uid}).status_code == 401


@pytest.mark.db
def test_patch_me(env):
    token, c = ask(env), env["c"]
    c.get("/api/auth/callback", params={"token": token})
    assert (
        c.patch("/api/auth/me", json={"tz": "Europe/Warsaw", "display_name": "Андрей"}).json()["tz"] == "Europe/Warsaw"
    )
    assert c.patch("/api/auth/me", json={"tz": "Mars/Base"}).status_code == 422
