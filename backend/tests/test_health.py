"""Задача #1: каркас сервера."""

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_health_ok_without_database(settings_env):
    settings_env(DATABASE_URL="postgresql+psycopg://x:x@127.0.0.1:1/none", APP_VERSION="9.9.9")
    r = TestClient(create_app()).get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert r.json()["version"] == "9.9.9"


def test_ready_503_when_database_down(settings_env):
    settings_env(DATABASE_URL="postgresql+psycopg://x:x@127.0.0.1:1/none")
    r = TestClient(create_app()).get("/ready")
    assert r.status_code == 503
    assert r.json()["db"] == "down"


def test_api_key_comes_from_env_and_is_hidden(settings_env):
    settings_env(ANTHROPIC_API_KEY="sk-ant-test-secret")
    s = Settings()
    assert s.anthropic_api_key.get_secret_value() == "sk-ant-test-secret"
    assert "sk-ant-test-secret" not in repr(s)
    assert "sk-ant-test-secret" not in str(s.model_dump())


def test_openapi_docs_available():
    r = TestClient(create_app()).get("/openapi.json")
    assert r.status_code == 200
    assert r.json()["info"]["title"] == "Ступени API"


def test_threadpool_is_widened_for_slow_ai_calls(settings_env):
    """Ожидание ИИ занимает поток на 10–60 с: пул по умолчанию (40) блокировал весь сервер под нагрузкой."""
    import anyio.to_thread
    from fastapi.testclient import TestClient

    from app.main import create_app

    settings_env(THREADPOOL_SIZE="123")
    seen = {}
    app = create_app()

    @app.get("/__pool")
    async def pool():
        seen["tokens"] = anyio.to_thread.current_default_thread_limiter().total_tokens
        return {}

    with TestClient(app) as c:
        c.get("/__pool")
    assert seen["tokens"] == 123
