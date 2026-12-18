"""Задача #7: API плана на PostgreSQL, ИИ — заглушка."""

import json
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.ai.deps import get_ai_service
from app.ai.llm import FakeLLM
from app.ai.service import AIService, DbLog
from app.main import create_app

pytestmark = pytest.mark.db
MON = date(2026, 12, 14)

STRATS = json.dumps(
    {
        "warning": "",
        "strategies": [
            {"name": f"S{i}", "idea": "i", "stages": ["А", "Б"], "weeks": 8, "load": 2, "score": 7} for i in range(3)
        ],
    }
)
PLAN = json.dumps(
    {
        "summary": "От знакомых к холодным контактам",
        "stages": [
            {
                "title": "Подготовка",
                "goal": "Понятно, что продаём",
                "tasks": [
                    {"title": "Описать услугу", "minutes": 40, "impact": 8, "difficulty": "easy", "priority": 1},
                    {
                        "title": "Найти клиентов среди знакомых",
                        "minutes": 90,
                        "impact": 9,
                        "difficulty": "hard",
                        "priority": 1,
                        "trains": "первым писать людям",
                    },
                    {"title": "Публиковать пост", "minutes": 30, "repeat": 3, "gap": 2, "impact": 6, "priority": 2},
                    {"title": "Разовый повтор", "minutes": 10, "repeat": 1},
                ],
            },
            {"title": "Продажи", "goal": "Первые клиенты", "tasks": [{"title": "Провести созвон", "minutes": 45}]},
        ],
    },
    ensure_ascii=False,
)
SPLIT = json.dumps(
    {
        "atomic": False,
        "format": "flow",
        "format_why": "есть развилка",
        "steps": [
            {
                "title": "Выписать 10 имён",
                "minutes": 10,
                "if_then": "Когда сяду после ужина…",
                "icon": "list",
                "say": "Пролистай контакты.",
            },
            {"title": "Написать сообщения", "minutes": 40, "icon": "message", "difficulty": "hard"},
            {"title": "Подождать 2 дня", "minutes": 5, "icon": "calendar", "branches": [{"if": "Ответили", "go": 4}]},
            {"title": "Созвониться", "minutes": 35, "icon": "call"},
        ],
    },
    ensure_ascii=False,
)


@pytest.fixture
def env(migrated, pg_url, settings_env):
    settings_env(DATABASE_URL=pg_url, ENVIRONMENT="test")
    with migrated.begin() as c:
        uid = c.execute(text("INSERT INTO users(email) VALUES ('a@x.io') RETURNING id")).scalar()
        other = c.execute(text("INSERT INTO users(email) VALUES ('b@x.io') RETURNING id")).scalar()
    llm = FakeLLM([])
    app = create_app()
    app.dependency_overrides[get_ai_service] = lambda: AIService(llm, DbLog(migrated))
    cl = TestClient(app)
    cl.headers["X-User-Id"] = str(uid)
    return {"db": migrated, "llm": llm, "c": cl, "uid": uid, "other": other, "app": app}


def goal_with_choice(env, days_off=(0,)):
    c = env["c"]
    g = c.post(
        "/api/goals",
        json={
            "title": "Найти первых 5 клиентов",
            "weeks": 4,
            "hours_per_day": 1,
            "level": "Новичок",
            "days_off": list(days_off),
        },
    ).json()
    env["llm"].replies.append(STRATS)
    sid = c.post(f"/api/goals/{g['id']}/strategies").json()["strategies"][0]["id"]
    c.post(f"/api/goals/{g['id']}/choose", json={"strategy_id": sid})
    return g["id"]


def built(env):
    gid = goal_with_choice(env)
    env["llm"].replies.append(PLAN)
    r = env["c"].post(f"/api/goals/{gid}/plan")
    assert r.status_code == 201, r.text
    return gid, r.json()


def task_by(plan, title):
    return next(t for s in plan["stages"] for t in s["tasks"] if t["title"] == title)


# --- построение плана ------------------------------------------------------------------------


def test_plan_needs_chosen_strategy(env):
    g = (
        env["c"]
        .post("/api/goals", json={"title": "Цель без выбора", "weeks": 4, "hours_per_day": 1, "level": "Новичок"})
        .json()
    )
    assert env["c"].post(f"/api/goals/{g['id']}/plan").status_code == 409


def test_build_and_read_plan(env):
    gid, plan = built(env)
    assert plan["summary"] == "От знакомых к холодным контактам"
    assert [s["title"] for s in plan["stages"]] == ["Подготовка", "Продажи"]
    assert task_by(plan, "Публиковать пост")["repeat"] == 3
    assert task_by(plan, "Разовый повтор")["repeat"] == 0  # «1 раз» — обычная задача
    prompt = env["llm"].calls[-1]["messages"][0].content
    assert "Выбранная стратегия: S0" in prompt
    assert env["c"].get(f"/api/goals/{gid}/plan").json() == plan
    env["llm"].replies.append(PLAN)
    assert env["c"].post(f"/api/goals/{gid}/plan").status_code == 409  # второй раз нельзя


def test_plan_of_other_user_is_404(env):
    gid, _ = built(env)
    env["c"].headers["X-User-Id"] = str(env["other"])
    assert env["c"].get(f"/api/goals/{gid}/plan").status_code == 404


# --- разбиение на шаги -----------------------------------------------------------------------


def test_split_saves_steps_with_format_and_branches(env):
    gid, plan = built(env)
    t = task_by(plan, "Найти клиентов среди знакомых")
    env["llm"].replies.append(SPLIT)
    r = env["c"].post(f"/api/tasks/{t['id']}/split")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["step_format"] == "flow" and out["step_format_why"] == "есть развилка"
    assert [u["icon"] for u in out["sub"]] == ["list", "message", "calendar", "call"]
    assert out["sub"][0]["if_then"].startswith("Когда сяду")
    assert out["sub"][2]["branches"] == [{"label": "Ответили", "to": out["sub"][3]["id"]}]
    assert all(u["impact"] == t["impact"] for u in out["sub"])
    assert env["c"].post(f"/api/tasks/{t['id']}/split").status_code == 409  # уже разбита


def test_split_atomic(env):
    gid, plan = built(env)
    t = task_by(plan, "Описать услугу")
    env["llm"].replies.append(json.dumps({"atomic": True, "tip": "Начни с того, кому помогаешь", "steps": []}))
    out = env["c"].post(f"/api/tasks/{t['id']}/split").json()
    assert out["atomic"] and out["tip"] == "Начни с того, кому помогаешь" and out["sub"] == []


def test_repeating_task_cannot_be_split(env):
    _, plan = built(env)
    assert env["c"].post(f"/api/tasks/{task_by(plan, 'Публиковать пост')['id']}/split").status_code == 409


# --- отметки выполнения ----------------------------------------------------------------------


def test_done_xp_and_undo(env):
    _, plan = built(env)
    hard = task_by(plan, "Найти клиентов среди знакомых")
    r = env["c"].post(f"/api/tasks/{hard['id']}/done", json={"done_on": str(MON)}).json()
    assert r["xp"] == 40 + 15 and r["task"]["is_done"]  # сложная + тренирует слабую сторону
    assert env["c"].post(f"/api/tasks/{hard['id']}/done").status_code == 409
    back = env["c"].delete(f"/api/tasks/{hard['id']}/done").json()
    assert back["xp"] == -55 and not back["task"]["is_done"]


def test_my_difficulty_changes_xp(env):
    _, plan = built(env)
    t = task_by(plan, "Описать услугу")
    p = env["c"].patch(f"/api/tasks/{t['id']}", json={"my_difficulty": "hard"}).json()
    assert p["effective_difficulty"] == "hard" and p["difficulty"] == "easy"
    assert env["c"].post(f"/api/tasks/{t['id']}/done").json()["xp"] == 40


def test_repeat_instances(env):
    _, plan = built(env)
    t = task_by(plan, "Публиковать пост")
    for k in range(3):
        r = env["c"].post(f"/api/tasks/{t['id']}/done").json()
        assert r["task"]["done_count"] == k + 1
    assert r["task"]["is_done"]
    assert env["c"].post(f"/api/tasks/{t['id']}/done").status_code == 409


def test_parent_with_steps_is_ticked_through_steps(env):
    _, plan = built(env)
    t = task_by(plan, "Найти клиентов среди знакомых")
    env["llm"].replies.append(SPLIT)
    steps = env["c"].post(f"/api/tasks/{t['id']}/split").json()["sub"]
    assert env["c"].post(f"/api/tasks/{t['id']}/done").status_code == 409
    for u in steps:
        env["c"].post(f"/api/tasks/{u['id']}/done")
    assert task_by(env["c"].get(f"/api/goals/{plan['goal_id']}/plan").json(), t["title"])["is_done"]


# --- план по дням ----------------------------------------------------------------------------


def test_schedule_days_and_planned_items(env):
    gid, plan = built(env)
    r = env["c"].get(f"/api/goals/{gid}/schedule", params={"today": str(MON)})
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["cap"] == 60 and s["days"][0]["date"] == str(MON)
    first = [i["title"] for i in s["days"][0]["items"]]
    # строго в порядке плана: после 40 мин следующая — сложная на 90, она не влезает, и день закрыт;
    # разовая на 10 мин стоит в плане ниже и не обгоняет её
    assert first == ["Описать услугу"]
    assert [i["title"] for i in s["days"][1]["items"]] == ["Найти клиентов среди знакомых"]
    assert all(date.fromisoformat(d["date"]).isoweekday() != 7 for d in s["days"])  # воскресенье выходной
    with env["db"].connect() as c:
        rows = c.execute(text("SELECT day, instance_no FROM planned_items")).all()
    assert rows == [(MON, 0)]
    # отметили в запланированный день — засчитано как «точно по плану»
    t = task_by(plan, "Описать услугу")
    assert env["c"].post(f"/api/tasks/{t['id']}/done", json={"done_on": str(MON)}).json()["was_planned"] is True
    s2 = env["c"].get(f"/api/goals/{gid}/schedule", params={"today": str(MON)}).json()
    assert s2["done_today"] == [t["id"]]


def test_schedule_reports_when_plan_does_not_fit(env):
    gid, _ = built(env)
    with env["db"].begin() as c:
        c.execute(text("UPDATE goals SET weeks = 1, hours_per_day = 0.25"))
        sid = c.execute(text("SELECT id FROM stages WHERE position = 1")).scalar()
        for i in range(20):  # 20 задач по 10 минут при 15 минутах в день — за неделю не успеть
            c.execute(
                text(
                    "INSERT INTO tasks(stage_id, position, title, minutes, impact) "
                    "VALUES (:s, :p, 'Мелкая задача', 10, 5)"
                ),
                {"s": sid, "p": 10 + i},
            )
    s = env["c"].get(f"/api/goals/{gid}/schedule", params={"today": str(date.today())}).json()
    assert s["fits"] is False and s["need_hours_per_day"] > 0.25
    assert date.fromisoformat(s["end"]) > date.fromisoformat(s["deadline"])


def test_schedule_uses_steps_instead_of_parent(env):
    gid, plan = built(env)
    t = task_by(plan, "Найти клиентов среди знакомых")
    env["llm"].replies.append(SPLIT)
    env["c"].post(f"/api/tasks/{t['id']}/split")
    s = env["c"].get(f"/api/goals/{gid}/schedule", params={"today": str(MON)}).json()
    titles = [i["title"] for d in s["days"] for i in d["items"]]
    assert "Найти клиентов среди знакомых" not in titles and "Выписать 10 имён" in titles
    step = next(i for d in s["days"] for i in d["items"] if i["title"] == "Выписать 10 имён")
    assert step["parent_title"] == t["title"] and step["trains"] == "первым писать людям"
    assert s["days"][-1]["date"] > str(MON + timedelta(days=3))
