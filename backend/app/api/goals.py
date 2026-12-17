"""API целей: создать цель, получить стратегии, выбрать одну, удалить.

Запрос к ИИ идёт вне транзакции: сначала читаем данные и закрываем соединение,
потом ждём модель (это секунды), потом коротко пишем результат.
"""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import Engine

from app.ai import agents
from app.ai.context import GoalContext
from app.ai.deps import get_ai_service
from app.ai.service import AIService
from app.ai.stream_json import StrategyStream
from app.api.deps import CurrentUser, current_user, engine
from app.api.streaming import stream_ai
from app.repo import goals as repo
from app.repo.profile import load_profile

router = APIRouter(prefix="/api/goals", tags=["цели"])


class GoalIn(BaseModel):
    title: str = Field(min_length=8, max_length=400, description="Цель своими словами, от 8 символов")
    weeks: int = Field(ge=1, le=104)
    hours_per_day: float = Field(gt=0, le=12)
    level: str = Field(min_length=1, max_length=60)
    hard_text: str = Field(default="", max_length=400, description="Что обычно даётся тяжело")
    days_off: list[int] = Field(default_factory=list, description="0 = вс … 6 = сб")

    @field_validator("title", "level", "hard_text")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()

    @field_validator("days_off")
    @classmethod
    def _days(cls, v: list[int]) -> list[int]:
        days = sorted(set(v))
        if any(d < 0 or d > 6 for d in days):
            raise ValueError("дни недели — числа от 0 (вс) до 6 (сб)")
        if len(days) == 7:
            raise ValueError("нельзя сделать выходными все 7 дней")
        return days


class StrategyOut(BaseModel):
    id: UUID
    position: int
    name: str
    idea: str
    stages: list[str]
    weeks: int
    load: int
    score: int
    fit: str
    risk: str
    why: str
    personal: str


class GoalOut(BaseModel):
    id: UUID
    title: str
    weeks: int
    hours_per_day: float
    level: str
    hard_text: str
    days_off: list[int]
    warning: str
    plan_summary: str
    chosen_strategy_id: UUID | None
    status: str
    created_at: datetime
    strategies: list[StrategyOut] = []


class GoalPatch(BaseModel):
    hours_per_day: float | None = Field(None, gt=0, le=12)
    days_off: list[int] | None = None

    @field_validator("days_off")
    @classmethod
    def _days(cls, v: list[int] | None) -> list[int] | None:
        return None if v is None else GoalIn._days(v)


class ChooseIn(BaseModel):
    strategy_id: UUID
    confirm: bool = Field(default=False, description="Подтвердить смену стратегии, если план уже построен")


User = Annotated[CurrentUser, Depends(current_user)]
Eng = Annotated[Engine, Depends(engine)]
AI = Annotated[AIService, Depends(get_ai_service)]


def _owned(eng: Engine, user: CurrentUser, goal_id: UUID) -> dict:
    with eng.connect() as c:
        goal = repo.get_goal(c, user.id, goal_id)
        if goal is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Цель не найдена")
        goal["strategies"] = repo.strategies(c, goal_id)
    return goal


def _ctx(goal: dict) -> GoalContext:
    return GoalContext(goal["title"], goal["weeks"], goal["hours_per_day"], goal["level"], goal["hard_text"])


@router.post("", status_code=status.HTTP_201_CREATED, response_model=GoalOut)
def create_goal(body: GoalIn, user: User, eng: Eng) -> dict:
    with eng.begin() as c:
        goal = repo.create_goal(c, user.id, body.model_dump())
    return {**goal, "strategies": []}


@router.get("", response_model=list[GoalOut])
def list_goals(user: User, eng: Eng) -> list[dict]:
    with eng.connect() as c:
        return repo.list_goals(c, user.id)


@router.get("/{goal_id}", response_model=GoalOut)
def get_goal(goal_id: UUID, user: User, eng: Eng) -> dict:
    return _owned(eng, user, goal_id)


@router.post("/{goal_id}/strategies", response_model=GoalOut)
def make_strategies(goal_id: UUID, user: User, eng: Eng, ai: AI) -> dict:
    """Стратег предлагает 3–4 стратегии. Повторный вызов заменяет список, пока стратегия не выбрана."""
    goal = _owned(eng, user, goal_id)
    if goal["chosen_strategy_id"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "Стратегия уже выбрана: смените её через выбор другой")
    with eng.connect() as c:
        profile = load_profile(c, user.id)
    out = agents.strategist(ai, _ctx(goal), profile, agents.Caller(user.id, user.tier))
    with eng.begin() as c:
        repo.replace_strategies(c, goal_id, out.warning, out.strategies)
    return _owned(eng, user, goal_id)


@router.post("/{goal_id}/strategies/stream", status_code=status.HTTP_200_OK)
def make_strategies_stream(goal_id: UUID, user: User, eng: Eng, ai: AI) -> StreamingResponse:
    """То же, что POST /strategies, но стратегии приходят по одной — строки JSON (NDJSON).

    События: {"type":"warning"} → {"type":"strategy","index":i,"strategy":{...}} … → {"type":"done","goal":{...}};
    "reset" и "error" — как у потокового плана.
    """
    goal = _owned(eng, user, goal_id)
    if goal["chosen_strategy_id"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "Стратегия уже выбрана: смените её через выбор другой")
    with eng.connect() as c:
        profile = load_profile(c, user.id)

    def work(on_text, on_retry) -> dict:
        out = agents.strategist(
            ai, _ctx(goal), profile, agents.Caller(user.id, user.tier), on_text=on_text, on_retry=on_retry
        )
        with eng.begin() as c:
            repo.replace_strategies(c, goal_id, out.warning, out.strategies)
        return {"type": "done", "goal": jsonable_encoder(GoalOut.model_validate(_owned(eng, user, goal_id)))}

    return stream_ai(
        StrategyStream(),
        work,
        name="strategies_stream",
        fallback="Не получилось подобрать стратегии. Попробуйте ещё раз.",
    )


@router.post("/{goal_id}/choose", response_model=GoalOut)
def choose(goal_id: UUID, body: ChooseIn, user: User, eng: Eng) -> dict:
    """Выбрать стратегию. Если план уже построен по другой стратегии, нужен confirm=true: старый план удаляется."""
    goal = _owned(eng, user, goal_id)
    if body.strategy_id not in {s["id"] for s in goal["strategies"]}:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Такой стратегии у этой цели нет")
    if goal["chosen_strategy_id"] == body.strategy_id:
        return goal
    with eng.begin() as c:
        plan_exists = repo.has_plan(c, goal_id)
        if plan_exists and not body.confirm:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "План уже построен. Сменить стратегию? Текущий план будет удалён"
            )
        repo.choose_strategy(c, goal_id, body.strategy_id, drop_plan=plan_exists)
    return _owned(eng, user, goal_id)


@router.patch("/{goal_id}", response_model=GoalOut)
def patch_goal(goal_id: UUID, body: GoalPatch, user: User, eng: Eng) -> dict:
    """Изменить часы в день и выходные. План по дням пересчитается сам."""
    _owned(eng, user, goal_id)
    with eng.begin() as c:
        repo.update_goal(c, goal_id, body.model_dump(exclude_none=True))
    return _owned(eng, user, goal_id)


@router.delete("/{goal_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_goal(goal_id: UUID, user: User, eng: Eng) -> Response:
    with eng.begin() as c:
        if not repo.delete_goal(c, user.id, goal_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Цель не найдена")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
