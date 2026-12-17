"""Сервер для сквозной проверки интерфейса: настоящий API и PostgreSQL, но ИИ и почта — заглушки.

python tools/e2e_server.py  (нужны DATABASE_URL и ENVIRONMENT=test)
GET /__test/mail отдаёт ссылку из последнего письма — так браузерный тест «открывает почту».
Только для тестов: в приложение этот файл не входит.
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import uvicorn  # noqa: E402

from app.ai.deps import get_ai_service  # noqa: E402
from app.ai.llm import Completion  # noqa: E402
from app.ai.service import AIService, DbLog  # noqa: E402
from app.db import get_engine  # noqa: E402
from app.main import create_app  # noqa: E402
from app.api.feedback import mailer_or_none  # noqa: E402
from app.services.mail import MemoryMailer, get_mailer  # noqa: E402

STRATS = {"warning": "", "strategies": [
    {"name": n, "idea": "Идея стратегии", "stages": ["Подготовка", "Первые клиенты"], "weeks": 8, "load": 2, "score": 9 - i,
     "fit": "Подходит новичку", "risk": "Можно застрять на подготовке", "why": "Быстрая обратная связь", "personal": ""}
    for i, n in enumerate(["Сначала знакомые", "Контент и доверие", "Холодные сообщения"])]}
PLAN = {"summary": "От знакомых к первым клиентам", "stages": [
    {"title": "Подготовка", "goal": "Понятно, что продаём", "tasks": [
        {"title": "Описать услугу в 3 предложениях", "minutes": 30, "impact": 8, "difficulty": "easy", "priority": 1,
         "why": "Без этого нечего предлагать", "done": "Текст готов"},
        {"title": "Найти клиентов среди знакомых", "minutes": 90, "impact": 9, "difficulty": "hard", "priority": 1,
         "why": "Самый короткий путь", "done": "Отправлено 10 сообщений", "trains": "первым писать людям"},
        {"title": "Публиковать пост о проекте", "minutes": 30, "repeat": 4, "gap": 2, "impact": 6}]},
    {"title": "Первые клиенты", "goal": "2 созвона", "tasks": [{"title": "Провести созвон", "minutes": 45}]}]}
SPLIT = {"atomic": False, "format": "flow", "format_why": "есть развилка — ответят или нет", "steps": [
    {"title": "Выписать 10 знакомых предпринимателей", "minutes": 10, "if_then": "Когда сяду за ноутбук после ужина, открою контакты",
     "icon": "list", "say": "Пролистай контакты и выпиши всех, у кого есть свой бизнес."},
    {"title": "Написать каждому короткое сообщение", "minutes": 40, "difficulty": "hard", "icon": "message",
     "say": "Три предложения: что делаешь и чем поможешь."},
    {"title": "Подождать ответа 2 дня", "minutes": 5, "icon": "calendar", "branches": [{"if": "Ответили", "go": 4}]},
    {"title": "Созвониться", "minutes": 35, "icon": "call", "say": "Больше спрашивай, чем рассказывай."}]}
PROFILE = {"summary": "Студент, делает ИИ-сервисы", "strengths": ["пишу код на Python"], "weaknesses": ["маркетинг"],
           "hard": ["писать незнакомым"], "easy": [], "unfinished": ["бросаю на рутине"], "style": ["вечером"],
           "motivators": ["видимый прогресс"], "blockers": ["соцсети"]}


# E2E_XSS=1: в каждую строку ответа «ИИ» подмешивается HTML с обработчиком событий.
# Если интерфейс где-то вставит ответ модели как HTML, сработает window.__xss — так проверяется XSS (tools/e2e_xss.py).
XSS = "<img src=x onerror=\"window.__xss=(window.__xss||0)+1\"><svg onload=\"window.__xss=1\">"
KEEP = {"op", "id", "icon", "format", "difficulty", "value", "stage", "go", "warning"}


def poison(v, key=""):
    if isinstance(v, dict):
        return {k: poison(x, k) for k, x in v.items()}
    if isinstance(v, list):
        return [poison(x, key) for x in v]
    if isinstance(v, str) and key not in KEEP and v:
        return XSS + v
    return v


class SmartFake:
    """Отвечает по первому предложению промпта, как настоящая модель отвечала бы по схеме."""

    def complete(self, *, model, system, messages, max_tokens, effort=None):
        # E2E_AI_DELAY=3 — «модель» думает 3 секунды, как настоящая (для нагрузочного теста)
        time.sleep(float(os.environ.get("E2E_AI_DELAY", "0")))
        p = messages[0].content
        if p.startswith("Ты — опытный стратег"):
            r = STRATS
        elif p.startswith("Ты — планировщик"):
            r = PLAN
        elif p.startswith("Ты помогаешь человеку начать"):
            r = SPLIT
        elif p.startswith("Ты проводишь интервью"):
            vague = "по-разному" in p
            r = {"clear": not vague, "followup": "Приведите пример из последней недели?" if vague else ""}
        elif p.startswith("Ты помогаешь человеку составить профиль"):
            r = PROFILE
        else:
            r = {"reply": "Сделал задачу про созвон полегче и поставил 2 часа в день.",
                 "ops": [{"op": "set_difficulty", "id": "t4", "value": "easy"}, {"op": "set_hours", "value": 2}]}
        if os.environ.get("E2E_XSS") == "1":
            r = poison(r)
        text = json.dumps(r, ensure_ascii=False)
        return Completion(text, 500, len(text) // 4)

    def stream(self, *, model, system, messages, max_tokens, on_text, effort=None):
        # как настоящая модель: текст приходит кусками; E2E_STREAM_DELAY — пауза между кусками
        out = self.complete(model=model, system=system, messages=messages, max_tokens=max_tokens, effort=effort)
        pause = float(os.environ.get("E2E_STREAM_DELAY", "0.03"))
        for i in range(0, len(out.text), 40):
            on_text(out.text[i : i + 40])
            time.sleep(pause)
        return out


mailer = MemoryMailer()
app = create_app()
app.dependency_overrides[get_ai_service] = lambda: AIService(SmartFake(), DbLog(get_engine()))
app.dependency_overrides[get_mailer] = lambda: mailer
app.dependency_overrides[mailer_or_none] = lambda: mailer


@app.get("/__test/mail")
def last_mail() -> dict:
    m = mailer.sent[-1]
    return {"to": m.to, "link": next(w for w in m.text.split() if w.startswith("http"))}


@app.get("/__test/mails")
def all_mails() -> list[dict]:
    return [{"to": m.to, "subject": m.subject, "reply_to": m.reply_to} for m in mailer.sent]


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8090, log_level="warning")
