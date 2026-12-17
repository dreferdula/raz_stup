"""Задача #4: сервис ИИ — разбор JSON, повтор, журнал, выбор модели, клиент Claude."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, text

from app.ai.jsonparse import BadJSON, extract_json
from app.ai.llm import AIUnavailable, AnthropicLLM, FakeLLM, Message
from app.ai.service import Agent, AIBadOutput, AIService, DbLog, MemoryLog, RequestRecord, model_for


class Strategy(BaseModel):
    name: str
    score: int = Field(ge=1, le=10)


class Strategies(BaseModel):
    strategies: list[Strategy] = Field(min_length=1)


GOOD = '{"strategies": [{"name": "Быстрый старт", "score": 8}]}'


# --- извлечение JSON -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        GOOD,
        f"```json\n{GOOD}\n```",
        f"Вот стратегии:\n{GOOD}\nУдачи!",
        "  \n" + GOOD + "  ",
    ],
)
def test_extract_json_variants(raw):
    assert extract_json(raw)["strategies"][0]["score"] == 8


def test_extract_json_braces_inside_strings():
    assert extract_json('ответ: {"a": "скобка } внутри и \\" кавычка", "b": [1, {"c": 2}]} конец') == {
        "a": 'скобка } внутри и " кавычка',
        "b": [1, {"c": 2}],
    }


def test_extract_json_array():
    assert extract_json("список: [1, 2, 3]") == [1, 2, 3]


@pytest.mark.parametrize("raw", ["просто текст", '{"a": 1', '{"a": 1,}'])
def test_extract_json_rejects(raw):
    with pytest.raises(BadJSON):
        extract_json(raw)


# --- сервис ----------------------------------------------------------------------------------


def make(replies):
    llm, journal = FakeLLM(replies), MemoryLog()
    return AIService(llm, journal), llm, journal


def test_ok_first_try():
    ai, llm, journal = make([GOOD])
    res = ai.run(Agent.strategist, system="s", prompt="цель", schema=Strategies)
    assert res.strategies[0].name == "Быстрый старт"
    assert len(llm.calls) == 1
    rec = journal.records[0]
    assert (rec.parsed_ok, rec.retried, rec.agent) == (True, False, Agent.strategist)
    assert rec.input_tokens == 100


def test_broken_json_retried_once_with_error_shown():
    ai, llm, journal = make(['{"strategies": [', GOOD])
    res = ai.run(Agent.strategist, system="s", prompt="цель", schema=Strategies)
    assert res.strategies[0].score == 8
    second = llm.calls[1]["messages"]
    assert [m.role for m in second] == ["user", "assistant", "user"]
    assert second[1].content == '{"strategies": ['
    assert "только исправленный JSON" in second[2].content
    rec = journal.records[0]
    assert (rec.parsed_ok, rec.retried, rec.input_tokens) == (True, True, 200)
    assert len(journal.records) == 1


def test_schema_violation_triggers_retry_with_field_name():
    ai, llm, journal = make(['{"strategies": [{"name": "X", "score": 15}]}', GOOD])
    ai.run(Agent.strategist, system="s", prompt="цель", schema=Strategies)
    assert "strategies.0.score" in llm.calls[1]["messages"][2].content
    assert journal.records[0].retried


def test_two_bad_answers_raise_and_are_logged():
    ai, llm, journal = make(["нет json", "снова нет"])
    with pytest.raises(AIBadOutput):
        ai.run(Agent.planner, system="s", prompt="p", schema=Strategies)
    assert len(llm.calls) == 2
    rec = journal.records[0]
    assert (rec.parsed_ok, rec.retried) == (False, True)


def test_unavailable_model_is_logged_and_reraised():
    ai, _, journal = make([AIUnavailable("RateLimitError")])
    with pytest.raises(AIUnavailable):
        ai.run(Agent.assistant, system="s", prompt="p", schema=Strategies)
    assert journal.records[0].parsed_ok is False


def test_user_id_goes_to_log():
    uid = uuid4()
    ai, _, journal = make([GOOD])
    ai.run(Agent.strategist, system="s", prompt="p", schema=Strategies, user_id=uid)
    assert journal.records[0].user_id == uid


@pytest.mark.parametrize(
    "agent,tier,expected",
    [
        (Agent.strategist, "pro", "claude-sonnet-5-5"),
        (Agent.planner, "pro", "claude-sonnet-5-5"),
        (Agent.profiler, "pro", "claude-sonnet-5-5"),
        (Agent.decomposer, "pro", "claude-haiku-5-5"),
        (Agent.assistant, "pro", "claude-haiku-5-5"),
        (Agent.interviewer, "pro", "claude-haiku-5-5"),
        (Agent.strategist, "free", "claude-haiku-5-5"),
    ],
)
def test_model_choice(agent, tier, expected):
    assert model_for(agent, tier) == expected


# --- клиент Claude API -----------------------------------------------------------------------


class FakeSDK:
    def __init__(self, error=None):
        self.error, self.sent = error, None
        self.messages = self

    def create(self, **kw):
        self.sent = kw
        if self.error:
            raise self.error
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text="{"), SimpleNamespace(type="text", text="}")],
            usage=SimpleNamespace(input_tokens=11, output_tokens=3),
        )


def test_anthropic_client_request_and_response():
    sdk = FakeSDK()
    out = AnthropicLLM(client=sdk).complete(
        model="m", system="sys", messages=[Message("user", "привет")], max_tokens=50
    )
    assert sdk.sent == {
        "model": "m",
        "max_tokens": 50,
        "system": "sys",
        "messages": [{"role": "user", "content": "привет"}],
    }
    assert (out.text, out.input_tokens, out.output_tokens) == ("{}", 11, 3)


def test_anthropic_api_error_becomes_unavailable():
    import anthropic
    import httpx

    err = anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com"))
    with pytest.raises(AIUnavailable):
        AnthropicLLM(client=FakeSDK(error=err)).complete(model="m", system="s", messages=[], max_tokens=1)


def test_missing_key_is_clear_error(settings_env):
    settings_env(ANTHROPIC_API_KEY="")
    with pytest.raises(AIUnavailable, match="ANTHROPIC_API_KEY"):
        AnthropicLLM()


# --- журнал в PostgreSQL ---------------------------------------------------------------------


def test_db_log_never_breaks_response():
    broken = DbLog(create_engine("postgresql+psycopg://x:x@127.0.0.1:1/none"))
    broken.write(RequestRecord(None, Agent.planner, "m", 1, 1, 1, True, False))  # не бросает


@pytest.mark.db
def test_db_log_writes_row(migrated):
    with migrated.begin() as c:
        uid = c.execute(text("INSERT INTO users(email) VALUES ('ai@example.com') RETURNING id")).scalar()
    ai = AIService(FakeLLM(["мусор", GOOD]), DbLog(migrated))
    ai.run(Agent.strategist, system="s", prompt="p", schema=Strategies, user_id=uid, tier="pro")
    with migrated.connect() as c:
        row = c.execute(text("SELECT agent, model, parsed_ok, retried, input_tokens FROM ai_requests")).one()
    assert tuple(row) == ("strategist", "claude-sonnet-5-5", True, True, 200)


# --- ответы API при сбоях ИИ -----------------------------------------------------------------


@pytest.mark.parametrize("exc,code", [(AIUnavailable("timeout"), 503), (AIBadOutput("score"), 502)])
def test_ai_errors_become_clear_http_answers(exc, code):
    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app()

    @app.get("/boom")
    def boom():
        raise exc

    r = TestClient(app).get("/boom")
    assert r.status_code == code
    assert "ИИ" in r.json()["detail"]
    assert "timeout" not in r.text and "score" not in r.text  # детали ошибки наружу не уходят


def test_retry_reason_is_logged_without_model_text(caplog):
    """Почему был повтор — видно в логе: причина и цифры, но не текст ответа модели."""
    ai, _, _ = make(['{"strategies": [{"name": "секретный текст"', GOOD])
    with caplog.at_level("WARNING", logger="app.ai.service"):
        ai.run(Agent.strategist, system="s", prompt="цель", schema=Strategies, max_tokens=4000)
    rec = next(r for r in caplog.records if r.getMessage() == "ai_retry")
    assert rec.agent == "strategist" and rec.max_tokens == 4000 and rec.stop_reason == "end_turn"
    assert "JSON" in rec.reason
    assert "секретный" not in str(vars(rec))


def test_text_log_format_shows_fields():
    import logging

    from app.observability import TextFormatter

    r = logging.makeLogRecord(
        {"msg": "ai_request", "levelname": "INFO", "name": "x", "agent": "planner", "latency_ms": 50100}
    )
    line = TextFormatter().format(r)
    assert line.endswith("ai_request agent=planner latency_ms=50100")


def test_truncated_answer_is_retried_fresh_and_shorter():
    """Ответ оборван по лимиту длины: повтор — заново с просьбой сжать, без обрезанного текста в запросе."""
    from app.ai.llm import Completion

    cut = Completion('{"strategies": [{"name": "Быстрый', 100, 4000, "max_tokens")
    ai, llm, journal = make([cut, GOOD])
    res = ai.run(Agent.strategist, system="s", prompt="цель", schema=Strategies, max_tokens=4000)
    assert res.strategies[0].name == "Быстрый старт"
    second = llm.calls[1]["messages"]
    assert [m.role for m in second] == ["user"]
    assert second[0].content.startswith("цель") and "не поместился в лимит длины" in second[0].content
    rec = journal.records[0]
    assert (rec.parsed_ok, rec.retried) == (True, True)


def test_effort_and_thinking_tokens_via_real_client_shape():
    """Уровень размышлений уходит в запрос только если задан; размышления видны в Completion."""
    from types import SimpleNamespace

    from app.ai.llm import AnthropicLLM

    calls = []

    class Msgs:
        def create(self, **kw):
            calls.append(kw)
            usage = SimpleNamespace(
                input_tokens=10, output_tokens=500, output_tokens_details=SimpleNamespace(thinking_tokens=420)
            )
            return SimpleNamespace(
                content=[SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text="{}")],
                usage=usage,
                stop_reason="end_turn",
            )

    client = SimpleNamespace(messages=Msgs())
    out = AnthropicLLM(client, effort="low").complete(model="m", system="s", messages=[], max_tokens=100)
    assert calls[0]["extra_body"] == {"output_config": {"effort": "low"}}
    assert (out.text, out.output_tokens, out.thinking_tokens) == ("{}", 500, 420)
    AnthropicLLM(client, effort="").complete(model="m", system="s", messages=[], max_tokens=100)
    assert "extra_body" not in calls[1]
    AnthropicLLM(client, effort="").complete(model="m", system="s", messages=[], max_tokens=100, effort="low")
    assert calls[2]["extra_body"] == {"output_config": {"effort": "low"}}  # уровень агента
    AnthropicLLM(client, effort="high").complete(model="m", system="s", messages=[], max_tokens=100, effort="low")
    assert calls[3]["extra_body"] == {"output_config": {"effort": "high"}}  # AI_EFFORT перекрывает


def test_planner_prompt_keeps_detailed_tasks():
    """Ограничение длины полей сделало задачи абстрактными (живой запуск) — его в промпте нет."""
    from app.ai import prompts

    text = prompts.render(
        "planner",
        goal="g",
        weeks=12,
        hours=2,
        level="l",
        hard="h",
        profile="",
        strategy_name="n",
        strategy_idea="i",
        strategy_stages="a",
    )
    assert "в каждом 3–6 задач" in text and "Пиши коротко" not in text
