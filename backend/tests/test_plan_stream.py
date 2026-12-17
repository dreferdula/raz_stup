"""План по этапам по мере готовности: разбор ответа на лету и поток событий с сервера."""

import json

import pytest

from app.ai.stream_json import PlanStream
from tests.test_plan_api import PLAN, env, goal_with_choice  # noqa: F401 — фикстура env

# --- разбор на лету ---------------------------------------------------------------------------


def feed_by(text: str, size: int) -> list[dict]:
    p, out = PlanStream(), []
    for i in range(0, len(text), size):
        out += p.feed(text[i : i + size])
    return out


@pytest.mark.parametrize("size", [1, 3, 50, 10_000])
def test_stages_come_one_by_one_whatever_the_chunks(size):
    ev = feed_by(PLAN, size)
    assert ev[0] == {"type": "summary", "text": "От знакомых к холодным контактам"}
    stages = [e for e in ev if e["type"] == "stage"]
    assert [s["index"] for s in stages] == [0, 1]
    assert stages[0]["stage"]["title"] == "Подготовка" and len(stages[0]["stage"]["tasks"]) == 4
    assert stages[1]["stage"]["tasks"][0]["title"] == "Провести созвон"


def test_stage_is_sent_as_soon_as_it_closes():
    p = PlanStream()
    first_end = PLAN.index('"title": "Продажи"')
    ev = p.feed(PLAN[:first_end])
    assert [e["type"] for e in ev] == ["summary", "stage"]
    assert p.feed(PLAN[first_end:])[0]["stage"]["title"] == "Продажи"


def test_braces_and_quotes_inside_strings_do_not_confuse():
    raw = json.dumps(
        {
            "stages": [
                {"title": 'Этап {1} "старт" ]', "tasks": [{"title": 'Сказать \\"нет\\" }{'}]},
                {"title": "Второй", "tasks": [{"title": "Т"}]},
            ],
            "summary": "в конце",
        },
        ensure_ascii=False,
    )
    ev = feed_by("```json\n" + raw + "\n```", 2)
    assert [e["stage"]["title"] for e in ev if e["type"] == "stage"] == ['Этап {1} "старт" ]', "Второй"]
    assert {"type": "summary", "text": "в конце"} in ev


def test_broken_stage_is_skipped_and_reset_starts_over():
    p = PlanStream()
    ev = p.feed('{"summary":"x","stages":[{"title":"","tasks":[]},{"title":"Ок","tasks":[{"title":"Т"}]}]}')
    assert [e["stage"]["title"] for e in ev if e["type"] == "stage"] == ["Ок"]
    p.reset()
    ev = p.feed('{"summary":"y","stages":[{"title":"Заново","tasks":[{"title":"Т"}]}]}')
    assert [e.get("text") or e["stage"]["title"] for e in ev] == ["y", "Заново"]


# --- сервер ------------------------------------------------------------------------------------


def events(r) -> list[dict]:
    return [json.loads(line) for line in r.text.splitlines() if line.strip()]


@pytest.mark.db
def test_stream_sends_stages_then_saved_plan(env):  # noqa: F811
    gid = goal_with_choice(env)
    env["llm"].replies.append(PLAN)
    r = env["c"].post(f"/api/goals/{gid}/plan/stream")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-ndjson")
    ev = events(r)
    assert [e["type"] for e in ev] == ["summary", "stage", "stage", "done"]
    plan = ev[-1]["plan"]
    assert plan["summary"] == "От знакомых к холодным контактам" and len(plan["stages"]) == 2
    assert plan["stages"][0]["tasks"][0]["id"]  # сохранён в базе — у задач есть id
    assert env["c"].get(f"/api/goals/{gid}/plan").json()["stages"][1]["title"] == "Продажи"


@pytest.mark.db
def test_stream_retry_resets_preview(env):  # noqa: F811
    gid = goal_with_choice(env)
    env["llm"].replies += ['{"summary":"x","stages":[{"title":"Обрыв","tasks":[{"title":"Т"}]},{"title"', PLAN]
    ev = events(env["c"].post(f"/api/goals/{gid}/plan/stream"))
    types = [e["type"] for e in ev]
    assert types[: types.index("reset")] == ["summary", "stage"]
    assert types[types.index("reset") + 1 :] == ["summary", "stage", "stage", "done"]


@pytest.mark.db
def test_stream_errors_keep_texts_and_codes(env):  # noqa: F811
    from app.ai.llm import AIUnavailable

    gid = goal_with_choice(env)
    env["llm"].replies.append(AIUnavailable("сеть"))
    ev = events(env["c"].post(f"/api/goals/{gid}/plan/stream"))
    assert ev == [{"type": "error", "status": 503, "detail": "ИИ временно недоступен, попробуйте через минуту"}]
    assert env["c"].get(f"/api/goals/{gid}/plan").json()["stages"] == []
    # ошибки до начала — обычные коды HTTP
    other = env["c"].post("/api/goals", json={"title": "Цель без выбора", "weeks": 4, "hours_per_day": 1, "level": "Н"})
    assert env["c"].post(f"/api/goals/{other.json()['id']}/plan/stream").status_code == 409


# --- стратегии потоком ------------------------------------------------------------------------


def test_strategy_stream_parser():
    from app.ai.stream_json import StrategyStream
    from tests.test_plan_api import STRATS

    p, ev = StrategyStream(), []
    for i in range(0, len(STRATS), 5):
        ev += p.feed(STRATS[i : i + 5])
    assert ev[0] == {"type": "warning", "text": ""}
    assert [e["strategy"]["name"] for e in ev if e["type"] == "strategy"] == ["S0", "S1", "S2"]
    assert [e["index"] for e in ev if e["type"] == "strategy"] == [0, 1, 2]


@pytest.mark.db
def test_strategies_stream_then_saved_goal(env):  # noqa: F811
    from tests.test_plan_api import STRATS

    c = env["c"]
    g = c.post("/api/goals", json={"title": "Найти первых 5 клиентов", "weeks": 6, "hours_per_day": 1, "level": "Н"})
    env["llm"].replies.append(STRATS)
    ev = events(c.post(f"/api/goals/{g.json()['id']}/strategies/stream"))
    assert [e["type"] for e in ev] == ["warning", "strategy", "strategy", "strategy", "done"]
    saved = ev[-1]["goal"]["strategies"]
    assert [s["name"] for s in saved] == ["S0", "S1", "S2"] and all(s["id"] for s in saved)
    assert c.get(f"/api/goals/{g.json()['id']}").json()["strategies"][0]["name"] == "S0"
    # стратегия уже выбрана — обычная ошибка HTTP до начала потока
    c.post(f"/api/goals/{g.json()['id']}/choose", json={"strategy_id": saved[0]["id"]})
    assert c.post(f"/api/goals/{g.json()['id']}/strategies/stream").status_code == 409
