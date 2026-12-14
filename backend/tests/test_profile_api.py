"""Задача #8: API профиля и интервью на PostgreSQL, ИИ — заглушка."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.ai.context import clarity
from app.ai.deps import get_ai_service
from app.ai.llm import AIUnavailable, FakeLLM
from app.ai.service import AIService, DbLog
from app.main import create_app

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "index.html"
PROFILE = json.dumps(
    {
        "summary": "Студент, делает ИИ-сервисы",
        "strengths": ["пишу код на Python"],
        "weaknesses": ["маркетинг", "Маркетинг"],
        "hard": ["писать незнакомым"],
        "easy": [],
        "unfinished": ["бросаю на рутине"],
        "style": ["вечером"],
        "motivators": ["прогресс"],
        "blockers": ["соцсети"],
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
    return {"db": migrated, "llm": llm, "c": cl, "uid": uid, "other": other}


# --- чёткость ответа: как в прототипе ---------------------------------------------------------

SAMPLES = [
    "по-разному",
    "нормально",
    "",
    "Например, вчера 3 раза переносил звонок клиенту",
    "Учусь на втором курсе, свободно 8–10 часов в неделю",
    "Когда устаю " * 40,
    "a b c d e f g h i j k l m n",
]


def test_clarity_examples():
    assert clarity("по-разному") < 35
    assert clarity("Например, на прошлой неделе 2 раза переносил звонок") >= 35


@pytest.mark.skipif(not shutil.which("node") or not FRONT.exists(), reason="нужен Node.js и прототип")
def test_clarity_matches_prototype():
    src = FRONT.read_text(encoding="utf-8")
    a = src.index("function clarity(a)")
    fn = src[a : src.index("\n", a)]
    js = fn + "\nconsole.log(JSON.stringify(JSON.parse(require('fs').readFileSync(0,'utf8')).map(clarity)))"
    out = subprocess.run(["node", "-e", js], input=json.dumps(SAMPLES), capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == [clarity(s) for s in SAMPLES]


# --- профиль ---------------------------------------------------------------------------------

db = pytest.mark.db  # тестам ниже нужен PostgreSQL


@db
def test_empty_profile(env):
    p = env["c"].get("/api/profile").json()
    assert p["items"] == [] and p["summary"] == "" and p["interview_answered"] == 0
    assert p["labels"]["weaknesses"] == "Слабые стороны" and len(p["labels"]) == 8


@db
def test_about_and_manual_items(env):
    c = env["c"]
    assert c.put("/api/profile/about", json={"about": "  Люблю ИИ  "}).json()["about"] == "Люблю ИИ"
    p = c.post("/api/profile/items", json={"kind": "strengths", "text": "объясняю сложное"}).json()
    c.post("/api/profile/items", json={"kind": "strengths", "text": "объясняю сложное"})  # дубль не добавится
    assert [(i["kind"], i["text"], i["source"]) for i in p["items"]] == [("strengths", "объясняю сложное", "manual")]
    assert len(c.get("/api/profile").json()["items"]) == 1
    assert c.post("/api/profile/items", json={"kind": "talents", "text": "x"}).status_code == 422
    assert c.post("/api/profile/items", json={"kind": "easy", "text": "   "}).status_code == 422
    item = p["items"][0]["id"]
    c.headers["X-User-Id"] = str(env["other"])
    assert c.delete(f"/api/profile/items/{item}").status_code == 404
    c.headers["X-User-Id"] = str(env["uid"])
    assert c.delete(f"/api/profile/items/{item}").json()["items"] == []


# --- интервью --------------------------------------------------------------------------------


@db
def test_interview_questions(env):
    iv = env["c"].get("/api/interview").json()
    assert iv["total"] == 12 and iv["answered"] == 0
    assert iv["questions"][0]["no"] == 1 and iv["questions"][0]["hint"].startswith("Например")


@db
def test_vague_answer_gets_followup(env):
    env["llm"].replies.append(json.dumps({"clear": False, "followup": "Приведите пример из последней недели?"}))
    r = env["c"].put("/api/interview/8", json={"answer": "по-разному"}).json()
    assert r["clear"] is False and r["followup_q"] == "Приведите пример из последней недели?"
    assert r["clarity"] < 35
    assert "Что чаще всего сбивает вас с плана?" in env["llm"].calls[0]["messages"][0].content
    r2 = env["c"].put("/api/interview/8/followup", json={"answer": "вчера час залип в ленте"}).json()
    assert r2["followup_a"] == "вчера час залип в ленте" and r2["clear"]


@db
def test_clear_answer_and_unchecked_and_ai_down(env):
    env["llm"].replies.extend([json.dumps({"clear": True, "followup": "лишнее"}), AIUnavailable("timeout")])
    c = env["c"]
    assert c.put("/api/interview/1", json={"answer": "Учусь, свободно 10 часов в неделю"}).json()["followup_q"] == ""
    assert c.put("/api/interview/2", json={"answer": "Запустить канал"}).json()["followup_q"] == ""  # ИИ упал
    assert c.put("/api/interview/3", json={"answer": "код"}, params={"check": "false"}).json()["followup_q"] is None
    assert c.put("/api/interview/3/followup", json={"answer": "x"}).status_code == 409
    assert c.put("/api/interview/13", json={"answer": "x"}).status_code == 422
    assert c.get("/api/interview").json()["answered"] == 3


@db
def test_new_answer_resets_followup(env):
    env["llm"].replies.extend([json.dumps({"clear": False, "followup": "Пример?"}), json.dumps({"clear": True})])
    c = env["c"]
    c.put("/api/interview/5", json={"answer": "откладываю всё"})
    c.put("/api/interview/5/followup", json={"answer": "звонки"})
    r = c.put("/api/interview/5", json={"answer": "Неделю не мог написать преподавателю"}).json()
    assert r["followup_q"] == "" and r["followup_a"] is None


# --- сборка профиля --------------------------------------------------------------------------


def answer_all(env):
    for no in range(1, 13):
        env["c"].put(
            f"/api/interview/{no}", json={"answer": f"Подробный ответ на вопрос номер {no}"}, params={"check": "false"}
        )


@db
def test_build_needs_material(env):
    assert env["c"].post("/api/profile/build").status_code == 422


@db
def test_build_profile_keeps_manual_items(env):
    c = env["c"]
    c.post("/api/profile/items", json={"kind": "strengths", "text": "объясняю сложное"})
    answer_all(env)
    env["llm"].replies.append(json.dumps({"clear": False, "followup": "Какой именно?"}))
    c.put("/api/interview/6", json={"answer": "маркетинг"})
    c.put("/api/interview/6/followup", json={"answer": "не понимаю, где искать клиентов"})
    env["llm"].replies.append(PROFILE)
    p = c.post("/api/profile/build").json()
    prompt = env["llm"].calls[-1]["messages"][0].content
    assert "Вопрос 1:" in prompt and "Уточнение: Какой именно?" in prompt
    assert env["llm"].calls[-1]["model"] == "claude-haiku-5-5"  # бесплатный тариф
    assert p["summary"] == "Студент, делает ИИ-сервисы"
    got = {(i["kind"], i["text"], i["source"]) for i in p["items"]}
    assert ("strengths", "объясняю сложное", "manual") in got
    assert ("weaknesses", "маркетинг", "interview") in got and ("weaknesses", "Маркетинг", "interview") not in got
    # пересборка заменяет пункты интервью, ручные остаются
    env["llm"].replies.append(json.dumps({"summary": "Новый", "strengths": ["быстро учусь"]}, ensure_ascii=False))
    p2 = c.post("/api/profile/build").json()
    assert {(i["text"], i["source"]) for i in p2["items"]} == {
        ("объясняю сложное", "manual"),
        ("быстро учусь", "interview"),
    }


@db
def test_profile_is_used_by_strategist(env):
    c = env["c"]
    c.post("/api/profile/items", json={"kind": "weaknesses", "text": "маркетинг"})
    g = c.post(
        "/api/goals", json={"title": "Запустить свой канал", "weeks": 8, "hours_per_day": 1, "level": "Новичок"}
    ).json()
    env["llm"].replies.append(json.dumps({"strategies": [{"name": "A"}]}))
    c.post(f"/api/goals/{g['id']}/strategies")
    assert "- Слабые стороны: маркетинг" in env["llm"].calls[-1]["messages"][0].content


@db
def test_clear_profile(env):
    c = env["c"]
    c.put("/api/profile/about", json={"about": "о себе"})
    c.post("/api/profile/items", json={"kind": "easy", "text": "код"})
    c.put("/api/interview/1", json={"answer": "учусь"}, params={"check": "false"})
    assert c.delete("/api/profile").status_code == 204
    p = c.get("/api/profile").json()
    assert (p["about"], p["items"], p["interview_answered"]) == ("", [], 0)
