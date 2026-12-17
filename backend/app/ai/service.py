"""Единая точка вызова ИИ-агентов.

Один вызов run():
1. выбирает модель по агенту и тарифу;
2. отправляет запрос;
3. достаёт JSON и проверяет его Pydantic-схемой;
4. если не вышло — один повтор: модели показывают её ответ и ошибку и просят только исправленный JSON;
5. пишет одну строку в журнал ai_requests: агент, модель, токены, задержка, parsed_ok, retried.
"""

import enum
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, TypeVar
from uuid import UUID

from pydantic import BaseModel, ValidationError
from sqlalchemy import Engine, text

from app.ai.jsonparse import BadJSON, extract_json
from app.ai.llm import LLM, AIUnavailable, Message
from app.config import get_settings

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class Agent(enum.StrEnum):
    strategist = "strategist"
    planner = "planner"
    decomposer = "decomposer"
    assistant = "assistant"
    profiler = "profiler"
    interviewer = "interviewer"


# Pro: стратегии, план и профиль — основная модель, остальное — быстрая (раздел 3.2 отчёта).
# Бесплатный тариф: всё на быстрой модели.
PRO_MAIN = {Agent.strategist, Agent.planner, Agent.profiler}


class AIBadOutput(Exception):
    """Модель дважды вернула ответ, который не проходит проверку."""


class AILimitExceeded(Exception):
    """Дневной лимит запросов к ИИ исчерпан."""

    def __init__(self, limit: int, tier: str):
        super().__init__(f"{tier}: {limit}")
        self.limit, self.tier = limit, tier


@dataclass
class RequestRecord:
    user_id: UUID | None
    agent: Agent
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    parsed_ok: bool
    retried: bool
    thinking_tokens: int = 0  # только в лог: сколько из output_tokens ушло на размышления


class RequestLog(Protocol):
    def write(self, rec: RequestRecord) -> None: ...

    def count_today(self, user_id: UUID) -> int: ...


class MemoryLog:
    def __init__(self):
        self.records: list[RequestRecord] = []

    def write(self, rec: RequestRecord) -> None:
        self.records.append(rec)

    def count_today(self, user_id: UUID) -> int:
        return sum(1 for r in self.records if r.user_id == user_id)


class DbLog:
    def __init__(self, engine: Engine):
        self.engine = engine

    def write(self, rec: RequestRecord) -> None:
        # в лог — только цифры: ни текста запроса, ни ответа модели, ни id пользователя
        log.info(
            "ai_request",
            extra={
                "agent": rec.agent.value,
                "model": rec.model,
                "latency_ms": rec.latency_ms,
                "input_tokens": rec.input_tokens,
                "output_tokens": rec.output_tokens,
                "parsed_ok": rec.parsed_ok,
                "retried": rec.retried,
                "thinking_tokens": rec.thinking_tokens,
            },
        )
        try:
            with self.engine.begin() as c:
                c.execute(
                    text(
                        "INSERT INTO ai_requests (user_id, agent, model, input_tokens, output_tokens, "
                        "latency_ms, parsed_ok, retried) VALUES (:user_id, :agent, :model, :input_tokens, "
                        ":output_tokens, :latency_ms, :parsed_ok, :retried)"
                    ),
                    {**rec.__dict__, "agent": rec.agent.value},
                )
        except Exception:
            # журнал не должен ронять ответ пользователю
            log.exception("не удалось записать ai_requests")

    def count_today(self, user_id: UUID) -> int:
        """Запросы пользователя с начала текущих суток по UTC."""
        try:
            with self.engine.connect() as c:
                return c.execute(
                    text(
                        "SELECT count(*) FROM ai_requests WHERE user_id = :u "
                        "AND created_at >= date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"
                    ),
                    {"u": user_id},
                ).scalar()
        except Exception:
            log.exception("не удалось посчитать ai_requests")
            return 0


def daily_limit(tier: str) -> int:
    s = get_settings()
    return s.pro_ai_requests_per_day if tier == "pro" else s.free_ai_requests_per_day


def model_for(agent: Agent, tier: str) -> str:
    s = get_settings()
    return s.model_main if tier == "pro" and agent in PRO_MAIN else s.model_fast


def _short(err: Exception) -> str:
    if isinstance(err, ValidationError):
        parts = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in err.errors()[:5]]
        return "; ".join(parts)
    return str(err)[:300]


class AIService:
    def __init__(self, llm: LLM, request_log: RequestLog):
        self.llm = llm
        self.log = request_log

    def run(
        self,
        agent: Agent,
        *,
        system: str,
        prompt: str,
        schema: type[T],
        user_id: UUID | None = None,
        tier: str = "free",
        max_tokens: int = 6000,
        effort: str | None = None,
        on_text: Callable[[str], None] | None = None,
        on_retry: Callable[[], None] | None = None,
    ) -> T:
        if user_id is not None:
            limit = daily_limit(tier)
            if self.log.count_today(user_id) >= limit:
                raise AILimitExceeded(limit, tier)
        model = model_for(agent, tier)
        messages = [Message("user", prompt)]
        tokens_in = tokens_out = thinking = 0
        retried = False
        started = time.monotonic()

        def record(ok: bool) -> None:
            self.log.write(
                RequestRecord(
                    user_id,
                    agent,
                    model,
                    tokens_in,
                    tokens_out,
                    int((time.monotonic() - started) * 1000),
                    ok,
                    retried,
                    thinking,
                )
            )

        for attempt in (1, 2):
            try:
                if on_text is not None and hasattr(self.llm, "stream"):
                    # потоковый ответ: текст уходит в on_text по мере генерации (план по этапам на экране)
                    out = self.llm.stream(
                        model=model,
                        system=system,
                        messages=messages,
                        max_tokens=max_tokens,
                        effort=effort,
                        on_text=on_text,
                    )
                else:
                    out = self.llm.complete(
                        model=model, system=system, messages=messages, max_tokens=max_tokens, effort=effort
                    )
                    if on_text is not None:
                        on_text(out.text)
            except AIUnavailable:
                record(False)
                raise
            tokens_in += out.input_tokens
            tokens_out += out.output_tokens
            thinking += out.thinking_tokens
            try:
                result = schema.model_validate(extract_json(out.text))
                record(True)
                return result
            except (BadJSON, ValidationError) as err:
                # причина повтора — в лог: только тип ошибки, место в схеме и цифры, без текста ответа
                log.warning(
                    "ai_retry" if attempt == 1 else "ai_bad_output",
                    extra={
                        "agent": agent.value,
                        "model": model,
                        "reason": _short(err),
                        "stop_reason": out.stop_reason,
                        "output_tokens": out.output_tokens,
                        "max_tokens": max_tokens,
                    },
                )
                if attempt == 2:
                    record(False)
                    raise AIBadOutput(_short(err)) from err
                retried = True
                if on_retry is not None:
                    on_retry()
                if out.stop_reason == "max_tokens":
                    # ответ обрезан по длине: просить «исправить» его бесполезно — второй будет таким же длинным.
                    # Повторяем заново с просьбой сжать; обрезанный ответ не отправляем — так быстрее и дешевле.
                    messages = [
                        Message(
                            "user",
                            prompt + "\n\nВажно: прошлый ответ не поместился в лимит длины и оборвался. "
                            "Сделай ответ заметно короче: меньше пунктов и короче формулировки.",
                        )
                    ]
                    continue
                messages += [
                    Message("assistant", out.text),
                    Message(
                        "user",
                        f"Ответ не прошёл проверку: {_short(err)}. "
                        "Пришли только исправленный JSON по той же схеме, без пояснений и без ```.",
                    ),
                ]
        raise AssertionError("недостижимо")
