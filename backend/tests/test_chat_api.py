"""Чат с помощником: операции меняют план в базе."""

import json
import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.ai.deps import get_ai_service
from app.ai.llm import FakeLLM
from app.ai.service import AIService, DbLog
from app.main import create_app

pytestmark = pytest.mark.db
PLAN = json.dumps(
    {
        "summary": "s",
        "stages": [
            {
                "title": "Старт",
                "tasks": [{"title": "Описать услугу", "minutes": 40}, {"title": "Пост", "minutes": 30, "repeat": 4}],
            },
            {"title": "Продажи", "tasks": [{"title": "Созвон", "minutes": 45}]},
        ],
    },
    ensure_ascii=False,
)


@pytest.fixture
def env(migrated, pg_url, settings_env):
    settings_env(DATABASE_URL=pg_url, ENVIRONMENT="test")
    with migrated.begin() as c:
        uid = c.execute(text("INSERT INTO users(email) VALUES ('a@x.io') RETURNING id")).scalar()
    llm = FakeLLM([json.dumps({"strategies": [{"name": "S"}]}), PLAN])
    app = create_app()
    app.dependency_overrides[get_ai_service] = lambda: AIService(llm, DbLog(migrated))
    c = TestClient(app)
    c.headers["X-User-Id"] = str(uid)
    g = c.post(
        "/api/goals", json={"title": "Найти клиентов", "weeks": 4, "hours_per_day": 1, "level": "Новичок"}
    ).json()
    return {"c": c, "llm": llm, "gid": g["id"], "db": migrated}


def with_plan(env):
    c, gid = env["c"], env["gid"]
    sid = c.post(f"/api/goals/{gid}/strategies").json()["strategies"][0]["id"]
    c.post(f"/api/goals/{gid}/choose", json={"strategy_id": sid})
    return c.post(f"/api/goals/{gid}/plan").json()


def test_chat_needs_plan(env):
    assert env["c"].post(f"/api/goals/{env['gid']}/chat", json={"message": "привет"}).status_code == 409


def test_ops_change_plan(env):
    with_plan(env)
    env["llm"].replies.append(
        json.dumps(
            {
                "reply": "Сделал полегче и добавил задачу",
                "ops": [
                    {"op": "set_difficulty", "id": "t1", "value": "easy"},
                    {"op": "set_priority", "id": "t1", "value": 1},
                    {"op": "edit_task", "id": "t2", "minutes": 20, "repeat": 6, "gap": 3},
                    {
                        "op": "add_task",
                        "stage": "s2",
                        "title": "Написать 5 знакомым",
                        "minutes": 30,
                        "difficulty": "hard",
                    },
                    {"op": "remove_task", "id": "t3"},
                    {"op": "set_hours", "value": 2.6},
                    {"op": "set_days_off", "value": [0, 6]},
                    {"op": "set_priority", "id": "t99", "value": 1},
                    {"op": "fly"},
                ],
            },
            ensure_ascii=False,
        )
    )
    r = env["c"].post(f"/api/goals/{env['gid']}/chat", json={"message": "сделай полегче"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["applied"] == 7 and body["dropped"] == 1
    assert [m["role"] for m in body["messages"]] == ["user", "assistant"] and body["messages"][1]["ops_applied"] == 7
    prompt = env["llm"].calls[-1]["messages"][0].content
    assert '"id":"t1"' in prompt and '"id":"s2"' in prompt
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-", prompt.split("Текущий план")[1][:2000])  # без UUID
    tasks = {t["title"]: t for s in body["plan"]["stages"] for t in s["tasks"]}
    assert tasks["Описать услугу"]["effective_difficulty"] == "easy" and tasks["Описать услугу"]["priority"] == 1
    assert (tasks["Пост"]["minutes"], tasks["Пост"]["repeat"], tasks["Пост"]["gap"]) == (20, 6, 3)
    assert "Созвон" not in tasks and tasks["Написать 5 знакомым"]["difficulty"] == "hard"
    goal = env["c"].get(f"/api/goals/{env['gid']}").json()
    assert goal["hours_per_day"] == 2.5 and goal["days_off"] == [0, 6]


def test_empty_stage_removed_and_history_used(env):
    with_plan(env)
    env["llm"].replies.extend(
        [
            json.dumps({"reply": "Убрал созвон", "ops": [{"op": "remove_task", "id": "t3"}]}, ensure_ascii=False),
            json.dumps({"reply": "Ок", "ops": []}, ensure_ascii=False),
        ]
    )
    c = env["c"]
    r = c.post(f"/api/goals/{env['gid']}/chat", json={"message": "убери созвон"}).json()
    assert [s["title"] for s in r["plan"]["stages"]] == ["Старт"]
    c.post(f"/api/goals/{env['gid']}/chat", json={"message": "спасибо"})
    prompt = env["llm"].calls[-1]["messages"][0].content
    assert "Человек: убери созвон" in prompt and "Ты: Убрал созвон" in prompt
    assert len(c.get(f"/api/goals/{env['gid']}/chat").json()["messages"]) == 4
