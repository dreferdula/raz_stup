"""API игровой системы: опыт, уровень, достижения и окна «!».

Проверка закономерностей запускается после каждой отметки выполнения и при открытии плана.
Новое окно приходит один раз: что уже показано, хранится в achievements и alerts.
"""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import Engine

from app.api.deps import CurrentUser, current_user, engine, user_today
from app.repo import game as repo
from app.repo import goals as goals_repo
from app.repo import plan as plan_repo
from app.services import game

router = APIRouter(prefix="/api", tags=["игра"])
User = Annotated[CurrentUser, Depends(current_user)]
Eng = Annotated[Engine, Depends(engine)]


class Action(BaseModel):
    act: str = Field(description="split_task | open_task | add_weakness | move_to_strengths | show_today")
    label: str
    value: str


class PopupOut(BaseModel):
    kind: str = Field(description="ach — достижение, warn — предупреждение «!», level — новый уровень")
    code: str
    title: str
    text: str
    xp: int = 0
    actions: list[Action] = []


class Level(BaseModel):
    xp: int
    level: int
    level_from: int
    level_to: int


class CheckOut(Level):
    events: list[PopupOut]


class Achievement(BaseModel):
    code: str
    title: str
    text: str
    earned_on: date | None
    xp: int


class GameOut(Level):
    achievements: list[Achievement] = Field(description="Постоянные достижения: полученные и ещё нет")
    special: list[Achievement] = Field(description="Полученные за этапы, половину плана, рост по слабым сторонам")


def _special(code: str) -> dict:
    if code.startswith("half-"):
        return {"title": "Половина пути", "text": "Выполнена половина плана"}
    if code.startswith("full-"):
        return {"title": "План выполнен", "text": "Все задачи плана сделаны"}
    if code.startswith("stage-"):
        return {"title": "Этап пройден", "text": "Ещё одна ступень позади."}
    if code.startswith("grow-"):
        weak, lv = code[5:].rsplit("-", 1)
        return {"title": f"«{weak}» — уровень {lv} из 5", "text": "Рост по слабой стороне"}
    return {"title": code, "text": ""}


def _level(xp: int) -> dict:
    lv = game.level_of(xp)
    return {"xp": xp, "level": lv, "level_from": game.level_floor(lv), "level_to": game.level_floor(lv + 1)}


def run_check(eng: Engine, user: CurrentUser, goal_id: UUID, today: date, xp_before: int | None = None) -> dict:
    """Проверить цель на новые достижения и закономерности, сохранить их и вернуть окна."""
    with eng.connect() as c:
        goal = goals_repo.get_goal(c, user.id, goal_id)
        if goal is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Цель не найдена")
        view = repo.goal_view(c, goal, plan_repo.load_plan(c, goal_id))
        evs, planned = repo.events(c, user.id), repo.planned(c, goal_id)
        earned, seen = set(repo.earned(c, user.id)), repo.seen(c, user.id)
        unfinished = repo.first_unfinished(c, user.id)
        before = repo.total_xp(c, user.id) if xp_before is None else xp_before
    popups = game.evaluate(evs, view, planned, earned, seen, today, unfinished) if view.stages else []
    with eng.begin() as c:
        repo.save(c, user.id, popups, today)
        xp = repo.total_xp(c, user.id)
    events = [p.__dict__ for p in popups]
    if game.level_of(xp) > game.level_of(before):
        lv = game.level_of(xp)
        events.append(
            {
                "kind": "level",
                "code": f"level-{lv}",
                "title": f"Уровень {lv}",
                "text": "Вы стабильно двигаетесь к цели. Так держать!",
                "xp": 0,
                "actions": [],
            }
        )
    return {**_level(xp), "events": events}


@router.get("/game", response_model=GameOut)
def get_game(user: User, eng: Eng) -> dict:
    with eng.connect() as c:
        xp, earned = repo.total_xp(c, user.id), repo.earned(c, user.id)
    base = {code for code, *_ in game.ACHIEVEMENTS}
    return {
        **_level(xp),
        "achievements": [
            {
                "code": code,
                "title": t,
                "text": d,
                "earned_on": earned.get(code, {}).get("earned_on"),
                "xp": earned.get(code, {}).get("xp", 30),
            }
            for code, t, d, _ in game.ACHIEVEMENTS
        ],
        "special": [{"code": k, **_special(k), **v} for k, v in earned.items() if k not in base],
    }


@router.post("/goals/{goal_id}/check", response_model=CheckOut)
def check(
    goal_id: UUID,
    user: User,
    eng: Eng,
    today: Annotated[date | None, Query(description="По умолчанию — сегодня у пользователя")] = None,
) -> dict:
    return run_check(eng, user, goal_id, today or user_today(eng, user))
