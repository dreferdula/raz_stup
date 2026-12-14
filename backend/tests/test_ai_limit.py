"""Задача #11: дневной лимит запросов к ИИ."""

import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import text

from app.ai.deps import get_ai_service
from app.ai.llm import FakeLLM
from app.ai.service import Agent, AILimitExceeded, AIService, DbLog, MemoryLog
from app.main import create_app


class Out(BaseModel):
    ok: bool


def test_free_limit_blocks_before_calling_model(settings_env):
    settings_env(FREE_AI_REQUESTS_PER_DAY="2")
    llm, uid = FakeLLM(['{"ok": true}'] * 3), uuid4()
    ai = AIService(llm, MemoryLog())
    for _ in range(2):
        ai.run(Agent.assistant, system="s", prompt="p", schema=Out, user_id=uid)
    with pytest.raises(AILimitExceeded) as e:
        ai.run(Agent.assistant, system="s", prompt="p", schema=Out, user_id=uid)
    assert e.value.limit == 2 and len(llm.calls) == 2  # третий запрос до модели не дошёл
    ai.run(Agent.assistant, system="s", prompt="p", schema=Out, user_id=uuid4())  # другой человек — свой лимит


def test_pro_has_own_limit_and_no_user_no_limit(settings_env):
    settings_env(FREE_AI_REQUESTS_PER_DAY="1", PRO_AI_REQUESTS_PER_DAY="3")
    uid, ai = uuid4(), AIService(FakeLLM(['{"ok": true}'] * 6), MemoryLog())
    for _ in range(3):
        ai.run(Agent.planner, system="s", prompt="p", schema=Out, user_id=uid, tier="pro")
    with pytest.raises(AILimitExceeded):
        ai.run(Agent.planner, system="s", prompt="p", schema=Out, user_id=uid, tier="pro")
    for _ in range(3):
        ai.run(Agent.planner, system="s", prompt="p", schema=Out)


@pytest.fixture
def env(migrated, pg_url, settings_env):
    settings_env(DATABASE_URL=pg_url, ENVIRONMENT="test", FREE_AI_REQUESTS_PER_DAY="2")
    with migrated.begin() as c:
        uid = c.execute(text("INSERT INTO users(email) VALUES ('a@x.io') RETURNING id")).scalar()
    llm = FakeLLM([])
    app = create_app()
    app.dependency_overrides[get_ai_service] = lambda: AIService(llm, DbLog(migrated))
    cl = TestClient(app)
    cl.headers["X-User-Id"] = str(uid)
    return {"db": migrated, "llm": llm, "c": cl, "uid": uid}


@pytest.mark.db
def test_db_counts_only_today(env):
    with env["db"].begin() as c:
        for when in ("now()", "now() - interval '2 days'"):
            c.execute(
                text(
                    f"INSERT INTO ai_requests(user_id, agent, model, parsed_ok, created_at) "
                    f"VALUES (:u, 'planner', 'm', true, {when})"
                ),
                {"u": env["uid"]},
            )
    assert DbLog(env["db"]).count_today(env["uid"]) == 1


@pytest.mark.db
def test_api_answers_429_with_clear_text(env):
    c = env["c"]
    g = c.post(
        "/api/goals", json={"title": "Запустить свой канал", "weeks": 8, "hours_per_day": 1, "level": "Новичок"}
    ).json()
    env["llm"].replies.extend([json.dumps({"strategies": [{"name": "A"}]})] * 3)
    assert c.post(f"/api/goals/{g['id']}/strategies").status_code == 200
    assert c.post(f"/api/goals/{g['id']}/strategies").status_code == 200
    r = c.post(f"/api/goals/{g['id']}/strategies")
    assert r.status_code == 429
    body = r.json()
    assert "бесплатно доступно 2 в день" in body["detail"] and body["limit"] == 2
    assert 0 < int(r.headers["retry-after"]) <= 86400 and body["reset_at"].endswith("+00:00")
    me = c.get("/api/auth/me").json()
    assert (me["ai_requests_today"], me["ai_limit"]) == (2, 2)
    # интервью не ломается: ответ сохраняется без уточнения
    a = c.put("/api/interview/1", json={"answer": "учусь и работаю"})
    assert a.status_code == 200 and a.json()["followup_q"] == ""
