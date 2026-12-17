"""Шесть агентов «Ступеней». Каждый: собрать промпт из шаблона и данных → AIService.run() → проверенный ответ.

Эндпоинты (задачи #6–#8) вызывают только эти функции и не знают о текстах промптов.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from app.ai import prompts
from app.ai.context import GoalContext, InterviewAnswer, Profile, hours, profile_block, profile_source
from app.ai.schemas import AssistantOut, DecomposerOut, InterviewerOut, PlannerOut, ProfilerOut, StrategistOut
from app.ai.service import Agent, AIService


@dataclass
class Caller:
    """Кто вызывает агента: для журнала ai_requests и выбора модели по тарифу."""

    user_id: UUID | None = None
    tier: str = "free"


@dataclass
class StrategyBrief:
    name: str
    idea: str
    stages: list[str]


@dataclass
class TaskBrief:
    title: str
    minutes: int
    why: str = ""
    done: str = ""


@dataclass
class ChatTurn:
    from_user: bool
    text: str


def strategist(
    ai: AIService,
    goal: GoalContext,
    profile: Profile | None,
    who: Caller,
    on_text: Callable[[str], None] | None = None,
    on_retry: Callable[[], None] | None = None,
) -> StrategistOut:
    out = ai.run(
        Agent.strategist,
        system=prompts.SYSTEM,
        prompt=prompts.render("strategist", **goal.values(), profile=profile_block(profile)),
        schema=StrategistOut,
        user_id=who.user_id,
        tier=who.tier,
        max_tokens=10000,  # живой запуск: ответ оборвался на 4000 — размышления модели съели половину
        # уровень по умолчанию модели: на low стратегии быстрее (11.5 с вместо ~15), но выигрыш 4 с, а здесь
        # самое «думающее» решение — разные подходы, честные оценки, риски, связь с профилем. Не проверено
        # сравнением — не рискуем. Опыт: AI_EFFORT=low в .env и сравнить на одной цели.
        effort=None,
        on_text=on_text,
        on_retry=on_retry,
    )
    for s in out.strategies:
        if s.weeks == 0:
            s.weeks = goal.weeks
    return out


def planner(
    ai: AIService,
    goal: GoalContext,
    strategy: StrategyBrief,
    profile: Profile | None,
    who: Caller,
    on_text: Callable[[str], None] | None = None,
    on_retry: Callable[[], None] | None = None,
) -> PlannerOut:
    return ai.run(
        Agent.planner,
        system=prompts.SYSTEM,
        prompt=prompts.render(
            "planner",
            **goal.values(),
            profile=profile_block(profile),
            strategy_name=strategy.name,
            strategy_idea=strategy.idea,
            strategy_stages=" → ".join(strategy.stages),
        ),
        schema=PlannerOut,
        user_id=who.user_id,
        tier=who.tier,
        max_tokens=16000,  # живой запуск: план — 8.6 тыс. токенов, из них 3.9 тыс. размышления
        # уровень размышлений — по умолчанию модели (medium): на low план строился за 24 с вместо 39,
        # но задачи были менее подробными; подробность плана — главная ценность, 39 с укладываются в 60
        effort=None,
        on_text=on_text,
        on_retry=on_retry,
    )


def decomposer(
    ai: AIService, goal: GoalContext, task: TaskBrief, profile: Profile | None, who: Caller
) -> DecomposerOut:
    return ai.run(
        Agent.decomposer,
        system=prompts.SYSTEM,
        prompt=prompts.render(
            "decomposer",
            **goal.values(),
            profile=profile_block(profile),
            task_title=task.title,
            task_minutes=task.minutes,
            task_why=task.why or "—",
            task_done=task.done or "—",
        ),
        schema=DecomposerOut,
        user_id=who.user_id,
        tier=who.tier,
        max_tokens=6000,
    )


def profiler(ai: AIService, answers: list[InterviewAnswer], about: str, who: Caller) -> ProfilerOut:
    source = profile_source(answers, about)
    if not source:
        raise ValueError("нет ни ответов интервью, ни рассказа о себе")
    return ai.run(
        Agent.profiler,
        system=prompts.SYSTEM,
        prompt=prompts.render("profiler", source=source),
        schema=ProfilerOut,
        user_id=who.user_id,
        tier=who.tier,
        max_tokens=6000,
    )


def interviewer(ai: AIService, question: str, answer: str, who: Caller) -> InterviewerOut:
    return ai.run(
        Agent.interviewer,
        system=prompts.SYSTEM,
        prompt=prompts.render("interviewer", question=question, answer=answer),
        schema=InterviewerOut,
        user_id=who.user_id,
        tier=who.tier,
        max_tokens=3000,
    )


def assistant(
    ai: AIService,
    plan: dict,
    hours_per_day: float,
    days_off: list[int],
    history: list[ChatTurn],
    message: str,
    profile: Profile | None,
    who: Caller,
) -> AssistantOut:
    """plan — компактный план: {goal, stages:[{id, title, tasks:[{id, title, min, ...}]}]}."""
    last = history[-6:]
    hist = "\n".join(("Человек: " if t.from_user else "Ты: ") + t.text for t in last) or "—"
    return ai.run(
        Agent.assistant,
        system=prompts.SYSTEM,
        prompt=prompts.render(
            "assistant",
            plan_json=json.dumps(plan, ensure_ascii=False, separators=(",", ":")),
            hours=hours(hours_per_day),
            days_off=json.dumps(days_off, separators=(",", ":")),
            profile=profile_block(profile),
            history=hist,
            message=message,
        ),
        schema=AssistantOut,
        user_id=who.user_id,
        tier=who.tier,
        max_tokens=4000,
    )
