"""Задача #9: опыт, достижения и предупреждения «!»."""

import json
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.ai.deps import get_ai_service
from app.ai.llm import FakeLLM
from app.ai.service import AIService, DbLog
from app.main import create_app
from app.services.game import Event, GoalView, StageView, TaskView, evaluate, level_floor, level_of, week_key

TODAY = date(2026, 12, 14)


def d(n):
    return TODAY - timedelta(days=n)


def goal(*tasks, stages=None):
    ts = [TaskView(*t) if isinstance(t, tuple) else t for t in tasks]
    st = stages or [StageView("s1", "Подготовка", ts)]
    return GoalView("g1", "Найти первых клиентов", st, {t.id: t for s in st for t in s.tasks})


def codes(popups):
    return [p.code for p in popups]


# --- уровни ----------------------------------------------------------------------------------


def test_levels():
    assert [level_of(x) for x in (0, 24, 25, 99, 100, 225)] == [1, 1, 2, 2, 3, 4]
    assert [level_floor(lv) for lv in (1, 2, 3)] == [0, 25, 100]
    assert week_key(date(2026, 12, 14)) == "2026-12-1" and week_key(date(2026, 12, 7)) == "2026-12-0"


# --- достижения ------------------------------------------------------------------------------


def test_first_task_and_only_once():
    g = goal(("t1", "Задача", True, "easy"), ("t2", "Ещё", False, "mid"))
    earned, seen = set(), set()
    p = evaluate([Event("t1", 0, TODAY, "easy")], g, {}, earned, seen, TODAY)
    assert codes(p) == ["first", "half-g1"] and p[0].xp == 30 and p[1].xp == 50
    assert evaluate([Event("t1", 0, TODAY, "easy")], g, {}, earned, seen, TODAY) == []


def test_streak_counts_from_yesterday():
    evs = [Event(f"t{i}", 0, d(i), "mid") for i in (1, 2, 3)]
    assert "streak3" in codes(evaluate(evs, goal(), {}, set(), set(), TODAY))
    gap = [Event("a", 0, d(1), "mid"), Event("b", 0, d(3), "mid"), Event("c", 0, d(4), "mid")]
    assert "streak3" not in codes(evaluate(gap, goal(), {}, set(), set(), TODAY))


def test_hard_ontime_uses():
    evs = [Event(f"t{i}", 0, TODAY, "hard", uses="код", on_time=True) for i in range(10)]
    got = codes(evaluate(evs, goal(), {}, set(), set(), TODAY))
    assert {"hard1", "hard5", "ontime10", "uses5"} <= set(got) and "hard15" not in got


def test_stage_and_full_plan():
    g = goal(
        stages=[
            StageView("s1", "Подготовка", [TaskView("a", "A", True, "mid")]),
            StageView("s2", "Продажи", [TaskView("b", "B", True, "mid")]),
        ]
    )
    got = codes(evaluate([], g, {}, set(), set(), TODAY))
    assert got == ["half-g1", "full-g1", "stage-g1-s1", "stage-g1-s2"]


def test_growth_levels_and_move_to_strengths():
    evs = [Event(f"t{i}", 0, d(i % 5), "mid", trains="Маркетинг") for i in range(20)]
    p = evaluate(evs, goal(), {}, set(), set(), TODAY)
    grow = [x for x in p if x.code.startswith("grow-")]
    assert [x.code for x in grow] == ["grow-маркетинг-5"] and grow[0].xp == 100
    move = next(x for x in p if x.code == "move-маркетинг")
    assert move.actions == [{"act": "move_to_strengths", "label": "Перенести", "value": "маркетинг"}]
    three = evaluate(evs[:3], goal(), {}, set(), set(), TODAY)
    assert "grow-маркетинг-2" in codes(three) and "move-маркетинг" not in codes(three)


# --- предупреждения --------------------------------------------------------------------------


def test_stuck_task_after_two_slips_then_four():
    g = goal(("t1", "Посмотреть 10 каналов про нейросети", False, "mid"), ("t2", "Другое", True, "easy"))
    planned = {d(2): [("t1", 0)], d(1): [("t1", 0)]}
    seen = set()
    p = evaluate([], g, planned, set(), seen, TODAY)
    stuck = next(x for x in p if x.code == "stuck-t1-2")
    assert stuck.kind == "warn" and "переносится уже 2 дн." in stuck.title
    assert [a["act"] for a in stuck.actions] == ["split_task", "open_task"]
    assert "stuck-t1-2" not in codes(evaluate([], g, planned, set(), seen, TODAY))
    planned.update({d(4): [("t1", 0)], d(3): [("t1", 0)]})
    assert "stuck-t1-4" in codes(evaluate([], g, planned, set(), seen, TODAY))


def test_done_on_planned_day_is_not_a_slip():
    g = goal(("t1", "Задача", True, "mid"))
    planned = {d(2): [("t1", 0)], d(1): [("t1", 0)]}
    p = evaluate([Event("t1", 0, d(2), "mid")], g, planned, set(), set(), TODAY)
    assert not [c for c in codes(p) if c.startswith("stuck")]


def test_step_cannot_be_split_again():
    g = goal(TaskView("s", "Шаг", False, "mid", is_step=True))
    p = evaluate([], g, {d(1): [("s", 0)], d(2): [("s", 0)]}, set(), set(), TODAY)
    assert [a["act"] for a in p[0].actions] == ["open_task"]


def test_weekly_slips_and_hard_avoidance():
    g = goal(("h1", "Сложная 1", False, "hard"), ("h2", "Сложная 2", False, "hard"), ("e", "Лёгкая", False, "easy"))
    planned = {d(1): [("h1", 0)], d(2): [("h2", 0)], d(3): [("e", 0)]}
    p = evaluate([], g, planned, set(), set(), TODAY)
    assert "slip7-2026-12-1" in codes(p) and "hard-2026-12-1" in codes(p)
    slip = next(x for x in p if x.code.startswith("slip7"))
    assert slip.actions[0]["act"] == "add_weakness" and "3" in slip.title


def test_old_slips_ignored():
    g = goal(("t1", "Задача", False, "mid"))
    assert evaluate([], g, {d(9): [("t1", 0)], d(10): [("t1", 0)]}, set(), set(), TODAY) == []


def test_stall_uses_profile_words():
    g = goal(("t1", "Задача", False, "mid"))
    planned = {d(1): [("t1", 0)], d(2): [("t1", 0)], d(3): [("t1", 0)]}
    p = evaluate([], g, planned, set(), set(), TODAY, unfinished="бросаю проекты через пару недель")
    stall = next(x for x in p if x.code == f"stall-{TODAY}")
    assert "«бросаю проекты через пару недель»" in stall.text
    # хотя бы одна выполненная задача за эти дни — тревоги нет
    assert f"stall-{TODAY}" not in codes(evaluate([Event("x", 0, d(2), "mid")], g, planned, set(), set(), TODAY))


# --- через API -------------------------------------------------------------------------------

PLAN = json.dumps(
    {
        "summary": "s",
        "stages": [
            {
                "title": "Старт",
                "tasks": [
                    {"title": "Лёгкая", "minutes": 20, "difficulty": "easy"},
                    {"title": "Сложная", "minutes": 30, "difficulty": "hard", "trains": "Маркетинг"},
                    {"title": "Ещё одна", "minutes": 20},
                ],
            }
        ],
    },
    ensure_ascii=False,
)


@pytest.fixture
def api(migrated, pg_url, settings_env):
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
    sid = c.post(f"/api/goals/{g['id']}/strategies").json()["strategies"][0]["id"]
    c.post(f"/api/goals/{g['id']}/choose", json={"strategy_id": sid})
    plan = c.post(f"/api/goals/{g['id']}/plan").json()
    tasks = {t["title"]: t["id"] for t in plan["stages"][0]["tasks"]}
    return {"c": c, "gid": g["id"], "t": tasks, "db": migrated, "uid": uid}


@pytest.mark.db
def test_done_returns_game_events_once(api):
    c, t = api["c"], api["t"]
    r = c.post(f"/api/tasks/{t['Сложная']}/done", json={"done_on": str(TODAY)}).json()
    assert r["xp"] == 55
    got = [e["code"] for e in r["game"]["events"]]
    assert got == ["first", "hard1", "level-3"]  # 55 за задачу + 30 + 30 = 115 опыта → уровень 3
    assert r["game"]["xp"] == 115 and r["game"]["level"] == 3 and r["game"]["level_to"] == 225
    r2 = c.post(f"/api/tasks/{t['Лёгкая']}/done", json={"done_on": str(TODAY)}).json()
    assert [e["code"] for e in r2["game"]["events"]] == [f"half-{api['gid']}"]
    g = c.get("/api/game").json()
    assert g["xp"] == 115 + 10 + 50
    first = next(a for a in g["achievements"] if a["code"] == "first")
    assert first["earned_on"] == str(TODAY)
    assert next(a for a in g["achievements"] if a["code"] == "streak7")["earned_on"] is None
    assert g["special"][0]["title"] == "Половина пути"


@pytest.mark.db
def test_check_finds_stuck_task_from_planned_days(api):
    c, t = api["c"], api["t"]
    with api["db"].begin() as conn:
        for n in (1, 2):
            conn.execute(
                text("INSERT INTO planned_items(goal_id, day, task_id, instance_no) VALUES (:g, :d, :t, 0)"),
                {"g": api["gid"], "d": d(n), "t": t["Ещё одна"]},
            )
    r = c.post(f"/api/goals/{api['gid']}/check", params={"today": str(TODAY)}).json()
    stuck = next(e for e in r["events"] if e["code"].startswith("stuck-"))
    assert stuck["actions"][0] == {"act": "split_task", "label": "Разбить на шаги", "value": t["Ещё одна"]}
    again = c.post(f"/api/goals/{api['gid']}/check", params={"today": str(TODAY)}).json()
    assert again["events"] == []
    with api["db"].connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM alerts")).scalar() == 1
