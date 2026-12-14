"""Задача #6: API целей на настоящем PostgreSQL, ИИ — заглушка."""

import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.ai.deps import get_ai_service
from app.ai.llm import AIUnavailable, FakeLLM
from app.ai.service import AIService, DbLog
from app.main import create_app
from app.repo.profile import load_profile

pytestmark = pytest.mark.db

GOAL = {
    "title": "Запустить Telegram-канал и набрать 1000 подписчиков",
    "weeks": 12,
    "hours_per_day": 1.5,
    "level": "Новичок",
    "hard_text": "писать тексты",
    "days_off": [0, 6, 6],
}


def strategies_reply(n=3, warning=""):
    return json.dumps(
        {
            "warning": warning,
            "strategies": [
                {
                    "name": f"Стратегия {i}",
                    "idea": "идея",
                    "stages": ["А", "Б"],
                    "weeks": 10,
                    "load": 2,
                    "score": 9 - i,
                    "fit": "f",
                    "risk": "r",
                    "why": "w",
                    "personal": "",
                }
                for i in range(n)
            ],
        },
        ensure_ascii=False,
    )


@pytest.fixture
def env(migrated, pg_url, settings_env):
    settings_env(DATABASE_URL=pg_url, ENVIRONMENT="test")
    with migrated.begin() as c:
        alice = c.execute(text("INSERT INTO users(email, tier) VALUES ('a@x.io', 'pro') RETURNING id")).scalar()
        bob = c.execute(text("INSERT INTO users(email) VALUES ('b@x.io') RETURNING id")).scalar()
    llm = FakeLLM([])
    app = create_app()
    app.dependency_overrides[get_ai_service] = lambda: AIService(llm, DbLog(migrated))
    client = TestClient(app)

    def as_(uid):
        client.headers["X-User-Id"] = str(uid)
        return client

    return {"db": migrated, "llm": llm, "as": as_, "alice": alice, "bob": bob, "client": client}


def new_goal(env, **over):
    r = env["as"](env["alice"]).post("/api/goals", json={**GOAL, **over})
    assert r.status_code == 201, r.text
    return r.json()


# --- создание и чтение -----------------------------------------------------------------------


def test_create_and_read_goal(env):
    g = new_goal(env)
    assert g["days_off"] == [0, 6] and g["hours_per_day"] == 1.5 and g["strategies"] == []
    c = env["as"](env["alice"])
    assert c.get(f"/api/goals/{g['id']}").json()["title"] == GOAL["title"]
    assert [x["id"] for x in c.get("/api/goals").json()] == [g["id"]]


@pytest.mark.parametrize(
    "bad",
    [
        {"title": "коротко"},
        {"days_off": [0, 1, 2, 3, 4, 5, 6]},
        {"days_off": [9]},
        {"hours_per_day": 100},
        {"weeks": 0},
    ],
)
def test_invalid_goal_rejected(env, bad):
    r = env["as"](env["alice"]).post("/api/goals", json={**GOAL, **bad})
    assert r.status_code == 422


# --- доступ ----------------------------------------------------------------------------------


def test_no_user_is_401(env):
    assert env["client"].get("/api/goals").status_code == 401


def test_unknown_user_is_401(env):
    assert env["as"](uuid4()).get("/api/goals").status_code == 401


def test_dev_header_closed_in_production(env, settings_env, pg_url):
    settings_env(ENVIRONMENT="production", DATABASE_URL=pg_url)
    assert env["as"](env["alice"]).get("/api/goals").status_code == 401


def test_other_users_goal_is_invisible(env):
    g = new_goal(env)
    bob = env["as"](env["bob"])
    assert bob.get("/api/goals").json() == []
    for method, path in [("get", ""), ("post", "/strategies"), ("delete", "")]:
        assert getattr(bob, method)(f"/api/goals/{g['id']}{path}").status_code == 404
    assert bob.post(f"/api/goals/{g['id']}/choose", json={"strategy_id": str(uuid4())}).status_code == 404


# --- стратегии -------------------------------------------------------------------------------


def test_strategies_generated_saved_and_logged(env):
    with env["db"].begin() as c:
        c.execute(
            text("INSERT INTO profile_items(user_id, kind, text) VALUES (:u, 'strengths', 'пишу код')"),
            {"u": env["alice"]},
        )
    env["llm"].replies.append(strategies_reply(3, warning="12 недель — впритык"))
    g = new_goal(env)
    r = env["as"](env["alice"]).post(f"/api/goals/{g['id']}/strategies")
    assert r.status_code == 200, r.text
    body = r.json()
    assert [s["position"] for s in body["strategies"]] == [1, 2, 3]
    assert body["warning"] == "12 недель — впритык"
    call = env["llm"].calls[0]
    assert call["model"] == "claude-sonnet-5-5"  # Алиса на тарифе Pro
    assert "- Сильные стороны: пишу код" in call["messages"][0].content
    with env["db"].connect() as c:
        row = c.execute(text("SELECT user_id, agent::text, parsed_ok FROM ai_requests")).one()
    assert tuple(row) == (env["alice"], "strategist", True)


def test_regenerate_replaces_strategies(env):
    env["llm"].replies.extend([strategies_reply(4), strategies_reply(3)])
    g = new_goal(env)
    c = env["as"](env["alice"])
    c.post(f"/api/goals/{g['id']}/strategies")
    assert len(c.post(f"/api/goals/{g['id']}/strategies").json()["strategies"]) == 3


def test_ai_down_returns_503_and_saves_nothing(env):
    env["llm"].replies.append(AIUnavailable("timeout"))
    g = new_goal(env)
    r = env["as"](env["alice"]).post(f"/api/goals/{g['id']}/strategies")
    assert r.status_code == 503
    with env["db"].connect() as c:
        assert c.execute(text("SELECT count(*) FROM strategies")).scalar() == 0


# --- выбор стратегии -------------------------------------------------------------------------


def goal_with_strategies(env):
    env["llm"].replies.append(strategies_reply(3))
    g = new_goal(env)
    return env["as"](env["alice"]).post(f"/api/goals/{g['id']}/strategies").json()


def test_choose_strategy_then_no_regeneration(env):
    g = goal_with_strategies(env)
    c = env["as"](env["alice"])
    sid = g["strategies"][1]["id"]
    assert c.post(f"/api/goals/{g['id']}/choose", json={"strategy_id": sid}).json()["chosen_strategy_id"] == sid
    assert c.post(f"/api/goals/{g['id']}/strategies").status_code == 409


def test_choose_foreign_strategy_is_404(env):
    g = goal_with_strategies(env)
    r = env["as"](env["alice"]).post(f"/api/goals/{g['id']}/choose", json={"strategy_id": str(uuid4())})
    assert r.status_code == 404


def test_change_strategy_with_plan_needs_confirm(env):
    g = goal_with_strategies(env)
    c = env["as"](env["alice"])
    s1, s2 = g["strategies"][0]["id"], g["strategies"][1]["id"]
    c.post(f"/api/goals/{g['id']}/choose", json={"strategy_id": s1})
    with env["db"].begin() as conn:
        conn.execute(text("INSERT INTO stages(goal_id, position, title) VALUES (:g, 1, 'Этап')"), {"g": g["id"]})
    r = c.post(f"/api/goals/{g['id']}/choose", json={"strategy_id": s2})
    assert r.status_code == 409 and "План уже построен" in r.json()["detail"]
    r = c.post(f"/api/goals/{g['id']}/choose", json={"strategy_id": s2, "confirm": True})
    assert r.json()["chosen_strategy_id"] == s2
    with env["db"].connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM stages")).scalar() == 0


# --- удаление --------------------------------------------------------------------------------


def test_delete_goal_cascades(env):
    g = goal_with_strategies(env)
    c = env["as"](env["alice"])
    assert c.delete(f"/api/goals/{g['id']}").status_code == 204
    assert c.get(f"/api/goals/{g['id']}").status_code == 404
    with env["db"].connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM strategies")).scalar() == 0


# --- профиль для промптов --------------------------------------------------------------------


def test_load_profile_with_growth(env):
    db, uid = env["db"], env["alice"]
    with db.begin() as c:
        assert load_profile(c, uid) is None
        c.execute(text("INSERT INTO profiles(user_id, summary) VALUES (:u, 'Студент')"), {"u": uid})
        c.execute(
            text("INSERT INTO profile_items(user_id, kind, text) VALUES (:u, 'weaknesses', 'Маркетинг')"), {"u": uid}
        )
        gid = c.execute(
            text(
                "INSERT INTO goals(user_id, title, weeks, hours_per_day, level) "
                "VALUES (:u, 'Цель для проверки', 4, 1, 'нов') RETURNING id"
            ),
            {"u": uid},
        ).scalar()
        sid = c.execute(
            text("INSERT INTO stages(goal_id, position, title) VALUES (:g, 1, 'Э') RETURNING id"), {"g": gid}
        ).scalar()
        tid = c.execute(
            text(
                "INSERT INTO tasks(stage_id, position, title, minutes, impact, trains, repeat_total) "
                "VALUES (:s, 1, 'Пост', 30, 5, 'Маркетинг', 10) RETURNING id"
            ),
            {"s": sid},
        ).scalar()
        for i in range(4):
            c.execute(
                text(
                    "INSERT INTO task_completions(task_id, instance_no, done_on, xp) VALUES (:t, :i, current_date, 35)"
                ),
                {"t": tid, "i": i},
            )
        p = load_profile(c, uid)
    assert p.summary == "Студент" and p.weaknesses == ["Маркетинг"]
    assert p.growth == {"маркетинг": 4}
