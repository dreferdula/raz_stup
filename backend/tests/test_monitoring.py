"""Задача #24: логи без секретов и личных данных, Sentry без PII, отчёт по запросам к ИИ."""

import json
import logging
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import ai_report
from app.ai.service import Agent, DbLog, RequestRecord
from app.main import create_app
from app.observability import JsonFormatter, RequestLog, init_sentry, scrub_event


def test_json_formatter_keeps_extra_fields():
    rec = logging.makeLogRecord({"name": "t", "levelname": "INFO", "msg": "http", "path": "/api/goals", "status": 200})
    data = json.loads(JsonFormatter().format(rec))
    assert data["msg"] == "http" and data["path"] == "/api/goals" and data["status"] == 200
    assert data["ts"].endswith("+00:00")


def test_request_log_has_route_template_and_no_query(caplog):
    app = create_app()

    @app.get("/__things/{thing_id}")
    def thing(thing_id: str):
        return {}

    with caplog.at_level(logging.INFO, logger="stupeni.http"):
        TestClient(app).get("/__things/abc123?token=SECRET-LOGIN-TOKEN&email=a@b.c")
    line = next(r for r in caplog.records if r.name == "stupeni.http")
    assert line.path == "/__things/{thing_id}" and line.status == 200 and line.method == "GET"
    dumped = JsonFormatter().format(line)
    assert "SECRET-LOGIN-TOKEN" not in dumped and "a@b.c" not in dumped and "abc123" not in dumped


def test_health_checks_are_not_logged_at_info(caplog):
    with caplog.at_level(logging.INFO, logger="stupeni.http"):
        TestClient(create_app()).get("/health")
    assert not [r for r in caplog.records if r.name == "stupeni.http" and r.levelno >= logging.INFO]


def test_request_log_middleware_is_installed():
    assert any(m.cls is RequestLog for m in create_app().user_middleware)


def test_scrub_event_removes_secrets_and_personal_data():
    event = {
        "request": {
            "url": "https://stupeni.app/api/auth/callback?token=SECRET",
            "query_string": "token=SECRET",
            "cookies": {"stupeni_session": "S"},
            "data": {"title": "Похудеть к лету"},
            "headers": {"Cookie": "stupeni_session=S", "X-User-Id": "u", "User-Agent": "Mozilla"},
        },
        "user": {"email": "a@b.c"},
    }
    out = scrub_event(event)
    assert out["request"]["url"] == "https://stupeni.app/api/auth/callback"
    assert out["request"]["headers"] == {"User-Agent": "Mozilla"}
    assert not {"query_string", "cookies", "data"} & out["request"].keys()
    assert "user" not in out
    assert "SECRET" not in json.dumps(out) and "Похудеть" not in json.dumps(out)


def test_sentry_only_with_dsn_and_without_pii(monkeypatch):
    import sentry_sdk

    calls = []
    monkeypatch.setattr(sentry_sdk, "init", lambda **kw: calls.append(kw))
    assert init_sentry("", "production", "1") is False and calls == []
    assert init_sentry("https://key@example.ingest.sentry.io/1", "production", "0.1.0") is True
    kw = calls[0]
    assert kw["send_default_pii"] is False and kw["before_send"] is scrub_event
    assert kw["environment"] == "production" and kw["release"] == "stupeni@0.1.0"


def test_ai_request_log_line_has_numbers_only(caplog):
    class NoDb:
        def begin(self):
            raise RuntimeError("нет базы")

    uid = uuid4()
    with caplog.at_level(logging.INFO, logger="app.ai.service"):
        DbLog(NoDb()).write(RequestRecord(uid, Agent.strategist, "claude-haiku-5-5", 900, 300, 1200, True, False))
    line = next(r for r in caplog.records if r.msg == "ai_request")
    assert line.agent == "strategist" and line.latency_ms == 1200 and line.output_tokens == 300
    assert str(uid) not in JsonFormatter().format(line)


# --- отчёт по ai_requests ---


@pytest.mark.db
def test_ai_report_numbers_and_requirement_flags(migrated):
    rows = (
        # стратег на Haiku: 10 запросов по 2 с, все разобраны
        [("strategist", "claude-haiku-5-5", 2000, 1000, 500, True, False)] * 10
        # планировщик на Sonnet: 4 запроса, один долгий (70 с > 60 с), один неразобран, один повтор
        + [("planner", "claude-sonnet-5-5", 20000, 3000, 2000, True, False)] * 2
        + [("planner", "claude-sonnet-5-5", 70000, 3000, 2000, True, True)]
        + [("planner", "claude-sonnet-5-5", 30000, 3000, 2000, False, False)]
    )
    with migrated.begin() as c:
        for agent, model, ms, t_in, t_out, ok, retried in rows:
            c.execute(
                text(
                    "INSERT INTO ai_requests(agent, model, latency_ms, input_tokens, output_tokens, parsed_ok, retried)"
                    " VALUES (:a, :m, :ms, :i, :o, :ok, :r)"
                ),
                {"a": agent, "m": model, "ms": ms, "i": t_in, "o": t_out, "ok": ok, "r": retried},
            )
        # старый запрос не попадает в отчёт за 7 дней
        c.execute(
            text(
                "INSERT INTO ai_requests(agent, model, latency_ms, parsed_ok, created_at) "
                "VALUES ('planner', 'claude-sonnet-5-5', 999999, false, now() - interval '30 days')"
            )
        )

    prices = ai_report.parse_prices(["claude-haiku-5-5=1:5", "claude-sonnet-5-5=3:15"])
    got = {r.agent: r for r in ai_report.collect(migrated, 7, prices)}

    s = got["strategist"]
    assert (s.n, s.avg_s, s.tokens_in, s.tokens_out, s.bad_share) == (10, 2.0, 10000, 5000, 0.0)
    assert s.cost_usd == pytest.approx((10000 * 1 + 5000 * 5) / 1e6) and s.problems == []

    p = got["planner"]
    assert p.n == 4 and p.bad_share == 0.25 and p.retry_share == 0.25 and p.p95_s > 60
    assert len(p.problems) == 2

    report = ai_report.render(list(got.values()), 7)
    assert "! planner" in report and "Нарушены требования" in report and "Всего запросов: 14" in report
    assert "Стоимость по указанным ценам: $" in report


@pytest.mark.db
def test_ai_report_empty(migrated):
    assert ai_report.render(ai_report.collect(migrated, 7), 7) == "За 7 дн. запросов к ИИ не было."
