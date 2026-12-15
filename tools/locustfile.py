"""Нагрузочный тест (задача #15): 100 одновременных пользователей, ИИ подменён.

Сервер: tools/e2e_server.py (ENVIRONMENT=test, ИИ — заглушка; E2E_AI_DELAY=N — «модель» отвечает N секунд).
Запуск:
    DATABASE_URL=... locust -f tools/locustfile.py --headless -u 100 -r 10 -t 2m \\
        --host http://127.0.0.1:8090 --csv load/run

Каждый виртуальный человек: создаётся в базе, строит цель → стратегии → план (это подготовка, имя «setup:*»),
дальше живёт обычной жизнью: открывает план и задачи на день, отмечает задачи, смотрит опыт и профиль,
изредка просит ИИ разбить задачу или пишет помощнику. Запросы к ИИ помечены «AI:» и в критерий
«p95 API без ИИ < 300 мс» не входят.
"""

import os
import random
import uuid

import psycopg
from locust import HttpUser, between, task

DSN = os.environ["DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")


class Person(HttpUser):
    wait_time = between(1, 3)

    def on_start(self):
        with psycopg.connect(DSN, autocommit=True) as c:
            uid = c.execute(
                "INSERT INTO users(email) VALUES (%s) RETURNING id", (f"load-{uuid.uuid4().hex[:12]}@example.com",)
            ).fetchone()[0]
        self.client.headers["X-User-Id"] = str(uid)
        goal = {"title": "Найти первых 5 клиентов", "weeks": 4, "hours_per_day": 1, "level": "Новичок", "days_off": [0]}
        self.gid = self.client.post("/api/goals", json=goal, name="setup: цель").json()["id"]
        sid = self.client.post(f"/api/goals/{self.gid}/strategies", name="setup: AI стратегии").json()["strategies"]
        self.client.post(f"/api/goals/{self.gid}/choose", json={"strategy_id": sid[0]["id"]}, name="setup: выбор")
        plan = self.client.post(f"/api/goals/{self.gid}/plan", name="setup: AI план").json()
        self.task_ids = [t["id"] for s in plan["stages"] for t in s["tasks"]]
        self.done: set[str] = set()
        self.splittable = list(self.task_ids)
        self.tickable = list(self.task_ids)  # разбитую на шаги задачу отмечают по шагам, саму её — нет

    # --- без ИИ: то, что человек делает каждый день ---

    @task(6)
    def open_plan(self):
        self.client.get(f"/api/goals/{self.gid}/plan", name="GET план")

    @task(6)
    def open_schedule(self):
        self.client.get(f"/api/goals/{self.gid}/schedule", name="GET задачи по дням")

    @task(3)
    def list_goals(self):
        self.client.get("/api/goals", name="GET цели")

    @task(3)
    def game(self):
        self.client.get("/api/game", name="GET опыт и достижения")

    @task(2)
    def me(self):
        self.client.get("/api/auth/me", name="GET кто я")

    @task(2)
    def profile(self):
        self.client.get("/api/profile", name="GET профиль")

    @task(4)
    def tick(self):
        tid = random.choice(self.tickable)
        if tid in self.done:
            if self.client.delete(f"/api/tasks/{tid}/done", name="DELETE отметка").ok:
                self.done.discard(tid)
        elif self.client.post(f"/api/tasks/{tid}/done", name="POST отметка").ok:
            self.done.add(tid)

    @task(1)
    def difficulty(self):
        tid = random.choice(self.task_ids)
        self.client.patch(f"/api/tasks/{tid}", json={"my_difficulty": random.choice(["easy", "mid", "hard"])},
                          name="PATCH сложность")

    # --- с ИИ: редко ---

    @task(1)
    def split(self):
        if not self.splittable:
            return
        tid = self.splittable.pop()
        if tid in self.done:  # выполненную задачу разбивать незачем
            return
        # 409 — задачу по правилам нельзя разбить (повторяющаяся, атомарная): это ожидаемый ответ, не сбой
        with self.client.post(f"/api/tasks/{tid}/split", name="AI: разбить задачу", catch_response=True) as r:
            if r.status_code == 409:
                r.success()
            elif r.ok and len(self.tickable) > 1:
                self.tickable.remove(tid)

    @task(1)
    def chat(self):
        self.client.post(f"/api/goals/{self.gid}/chat", json={"message": "сделай полегче"}, name="AI: помощник")
