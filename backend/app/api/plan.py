"""API плана: построить план по выбранной стратегии, разбить задачу на шаги,
отметить выполнение, план по дням.
"""

import json
import logging
import math
import queue
import threading
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import Engine, text

from app.ai import agents
from app.ai.context import GoalContext
from app.ai.deps import get_ai_service
from app.ai.llm import AIUnavailable
from app.ai.service import AIBadOutput, AILimitExceeded, AIService
from app.ai.stream_json import PlanStream
from app.api.deps import CurrentUser, current_user, engine, user_today
from app.api.game import CheckOut, run_check
from app.repo import chat as chat_repo
from app.repo import game as game_repo
from app.repo import goals as goals_repo
from app.repo import plan as repo
from app.repo.profile import load_profile
from app.services import scheduler as sch

router = APIRouter(tags=["план"])
log = logging.getLogger(__name__)
User = Annotated[CurrentUser, Depends(current_user)]
Eng = Annotated[Engine, Depends(engine)]
AI = Annotated[AIService, Depends(get_ai_service)]
Diff = Literal["easy", "mid", "hard"]


class Branch(BaseModel):
    label: str
    to: UUID


class TaskOut(BaseModel):
    id: UUID
    position: int
    title: str
    minutes: int
    impact: int
    impact_why: str
    difficulty: Diff
    my_difficulty: Diff | None
    effective_difficulty: Diff
    priority: int
    why: str
    done_criteria: str
    personal: str
    trains: str
    uses: str
    repeat: int
    gap: int
    done_count: int
    is_done: bool
    done_on: date | None
    atomic: bool
    tip: str
    if_then: str
    icon: str
    say: str
    branches: list[Branch]
    step_format: str | None
    step_format_why: str
    mind_map: dict[str, Any] | None
    sub: list["TaskOut"] = []


class StageOut(BaseModel):
    id: UUID
    position: int
    title: str
    result: str
    tasks: list[TaskOut]


class PlanOut(BaseModel):
    goal_id: UUID
    summary: str
    stages: list[StageOut]


class DoneIn(BaseModel):
    done_on: date | None = Field(default=None, description="По умолчанию — сегодня по часовому поясу пользователя")


class DoneOut(BaseModel):
    task: TaskOut
    xp: int = Field(description="Сколько опыта дала (или забрала) эта отметка")
    was_planned: bool | None = None
    game: CheckOut | None = Field(None, description="Уровень и новые окна: достижения, предупреждения «!»")


class TaskPatch(BaseModel):
    my_difficulty: Diff | None = Field(description="«Для меня это»: легко / средне / сложно; null — как оценил ИИ")


class DayItem(BaseModel):
    task_id: UUID
    parent_id: UUID | None
    title: str
    parent_title: str | None
    minutes: int
    difficulty: Diff
    instance_no: int
    repeat: int
    trains: str


class DayOut(BaseModel):
    date: date
    used: int
    cap: int
    items: list[DayItem]


class ScheduleOut(BaseModel):
    today: date
    cap: int
    left_minutes: int
    end: date
    deadline: date
    fits: bool
    need_hours_per_day: float | None = Field(description="Сколько часов в день нужно, чтобы успеть к сроку")
    done_today: list[UUID]
    days: list[DayOut]


# --- вспомогательное -------------------------------------------------------------------------


def _goal(eng: Engine, user: CurrentUser, goal_id: UUID) -> dict:
    with eng.connect() as c:
        g = goals_repo.get_goal(c, user.id, goal_id)
    if g is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Цель не найдена")
    return g


def _task(eng: Engine, user: CurrentUser, task_id: UUID) -> dict:
    with eng.connect() as c:
        t = repo.owned_task(c, user.id, task_id)
    if t is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Задача не найдена")
    return t


def _plan_out(eng: Engine, goal: dict) -> dict:
    with eng.connect() as c:
        stages = repo.load_plan(c, goal["id"])
    return {"goal_id": goal["id"], "summary": goal["plan_summary"], "stages": stages}


def _task_out(eng: Engine, user: CurrentUser, task_id: UUID) -> dict:
    t = _task(eng, user, task_id)
    with eng.connect() as c:
        t["sub"] = [
            repo._task(dict(r))
            for r in c.execute(
                text(
                    f"SELECT {repo.TASK_COLS} FROM tasks t {repo.DONE_JOIN} WHERE t.parent_id = :p ORDER BY t.position"
                ),
                {"p": task_id},
            ).mappings()
        ]
    if t["sub"]:
        t["is_done"] = all(u["is_done"] for u in t["sub"])
    return t


def _ctx(g: dict) -> GoalContext:
    return GoalContext(g["title"], g["weeks"], g["hours_per_day"], g["level"], g["hard_text"])


# --- план ------------------------------------------------------------------------------------


@router.post("/api/goals/{goal_id}/plan", response_model=PlanOut, status_code=status.HTTP_201_CREATED)
def build_plan(goal_id: UUID, user: User, eng: Eng, ai: AI) -> dict:
    """Планировщик раскладывает выбранную стратегию на этапы и задачи."""
    goal = _goal(eng, user, goal_id)
    if not goal["chosen_strategy_id"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "Сначала выберите стратегию")
    with eng.connect() as c:
        if repo.has_plan(c, goal_id):
            raise HTTPException(status.HTTP_409_CONFLICT, "План уже построен")
        s = next(x for x in goals_repo.strategies(c, goal_id) if x["id"] == goal["chosen_strategy_id"])
        profile = load_profile(c, user.id)
    out = agents.planner(
        ai,
        _ctx(goal),
        agents.StrategyBrief(s["name"], s["idea"], s["stages"]),
        profile,
        agents.Caller(user.id, user.tier),
    )
    with eng.begin() as c:
        if repo.has_plan(c, goal_id):  # пока думал ИИ, план мог появиться из другой вкладки
            raise HTTPException(status.HTTP_409_CONFLICT, "План уже построен")
        repo.save_plan(c, goal_id, out)
    return _plan_out(eng, _goal(eng, user, goal_id))


def _ai_error(exc: Exception) -> dict:
    """Ошибка ИИ → событие потока; тексты те же, что у обработчиков ошибок в main.py."""
    if isinstance(exc, AILimitExceeded):
        reset = (datetime.now(UTC) + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        detail = (
            f"На сегодня запросы к ИИ закончились: бесплатно доступно {exc.limit} в день. "
            "Завтра лимит обновится, а план и отметки работают и без ИИ."
            if exc.tier != "pro"
            else f"Сегодня уже {exc.limit} запросов к ИИ — это наш защитный предел. Завтра он обновится."
        )
        return {"type": "error", "status": 429, "detail": detail, "reset_at": reset.isoformat()}
    if isinstance(exc, AIUnavailable):
        return {"type": "error", "status": 503, "detail": "ИИ временно недоступен, попробуйте через минуту"}
    if isinstance(exc, AIBadOutput):
        return {"type": "error", "status": 502, "detail": "ИИ ответил некорректно, попробуйте ещё раз"}
    if isinstance(exc, HTTPException):
        return {"type": "error", "status": exc.status_code, "detail": str(exc.detail)}
    return {"type": "error", "status": 500, "detail": "Не получилось построить план. Попробуйте ещё раз."}


@router.post("/api/goals/{goal_id}/plan/stream", status_code=status.HTTP_200_OK)
def build_plan_stream(goal_id: UUID, user: User, eng: Eng, ai: AI) -> StreamingResponse:
    """То же, что POST /plan, но этапы приходят по мере готовности — строки JSON (NDJSON).

    События: {"type":"summary"} → {"type":"stage","index":i,"stage":{...}} … → {"type":"done","plan":{...}}.
    {"type":"reset"} — модель повторяет ответ после ошибки, показанные этапы надо убрать.
    {"type":"error","status":…,"detail":…} — те же ошибки и тексты, что у обычного запроса.
    Этапы до "done" — предпросмотр: в базу план попадает только целиком и после проверки схемой.
    """
    goal = _goal(eng, user, goal_id)
    if not goal["chosen_strategy_id"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "Сначала выберите стратегию")
    with eng.connect() as c:
        if repo.has_plan(c, goal_id):
            raise HTTPException(status.HTTP_409_CONFLICT, "План уже построен")
        s = next(x for x in goals_repo.strategies(c, goal_id) if x["id"] == goal["chosen_strategy_id"])
        profile = load_profile(c, user.id)

    events: queue.Queue = queue.Queue()
    parser = PlanStream()

    def on_text(chunk: str) -> None:
        for ev in parser.feed(chunk):
            events.put(ev)

    def on_retry() -> None:
        parser.reset()
        events.put({"type": "reset"})

    def work() -> None:
        # ИИ отвечает в отдельном потоке, а ответ сервера читает события из очереди — так этапы
        # уходят в браузер, не дожидаясь конца. Транзакция с базой — только после ответа ИИ.
        try:
            out = agents.planner(
                ai,
                _ctx(goal),
                agents.StrategyBrief(s["name"], s["idea"], s["stages"]),
                profile,
                agents.Caller(user.id, user.tier),
                on_text=on_text,
                on_retry=on_retry,
            )
            with eng.begin() as c:
                if repo.has_plan(c, goal_id):
                    raise HTTPException(status.HTTP_409_CONFLICT, "План уже построен")
                repo.save_plan(c, goal_id, out)
            plan = PlanOut.model_validate(_plan_out(eng, _goal(eng, user, goal_id)))
            events.put({"type": "done", "plan": jsonable_encoder(plan)})
        except (AIUnavailable, AILimitExceeded, AIBadOutput, HTTPException) as e:
            events.put(_ai_error(e))
        except Exception as e:  # noqa: BLE001 — поток не должен падать молча: браузер ждёт ответа
            log.exception("plan_stream_failed")
            events.put(_ai_error(e))
        finally:
            events.put(None)

    threading.Thread(target=work, name="plan-stream", daemon=True).start()

    def body():
        while (ev := events.get()) is not None:
            yield json.dumps(ev, ensure_ascii=False) + "\n"

    return StreamingResponse(
        body(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    )


@router.get("/api/goals/{goal_id}/plan", response_model=PlanOut)
def get_plan(goal_id: UUID, user: User, eng: Eng) -> dict:
    return _plan_out(eng, _goal(eng, user, goal_id))


# --- задачи ----------------------------------------------------------------------------------


@router.post("/api/tasks/{task_id}/split", response_model=TaskOut)
def split_task(task_id: UUID, user: User, eng: Eng, ai: AI) -> dict:
    """Декомпозитор разбивает задачу на шаги и сам выбирает формат: чек-лист, схема или карта темы."""
    t = _task(eng, user, task_id)
    if t["parent_id"] or t["repeat"] or t["sub_count"] or t["atomic"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "Эту задачу нельзя разбить на шаги")
    with eng.connect() as c:
        profile = load_profile(c, user.id)
    goal = {
        "title": t["goal_title"],
        "weeks": t["weeks"],
        "hours_per_day": t["hours_per_day"],
        "level": t["level"],
        "hard_text": t["hard_text"],
    }
    out = agents.decomposer(
        ai,
        _ctx(goal),
        agents.TaskBrief(t["title"], t["minutes"], t["why"], t["done_criteria"]),
        profile,
        agents.Caller(user.id, user.tier),
    )
    with eng.begin() as c:
        repo.save_split(c, t, out)
    return _task_out(eng, user, task_id)


@router.post("/api/tasks/{task_id}/done", response_model=DoneOut)
def mark_done(task_id: UUID, user: User, eng: Eng, body: DoneIn | None = None) -> dict:
    t = _task(eng, user, task_id)
    if t["sub_count"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "Отмечайте шаги внутри задачи")
    if t["is_done"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "Задача уже выполнена")
    day = (body.done_on if body else None) or user_today(eng, user)
    with eng.connect() as c:
        xp_before = game_repo.total_xp(c, user.id)
    with eng.begin() as c:
        res = repo.complete(c, t, t["goal_id"], day)
    g = run_check(eng, user, t["goal_id"], day, xp_before)
    return {"task": _task_out(eng, user, task_id), "xp": res["xp"], "was_planned": res["was_planned"], "game": g}


@router.delete("/api/tasks/{task_id}/done", response_model=DoneOut)
def undo_done(task_id: UUID, user: User, eng: Eng) -> dict:
    t = _task(eng, user, task_id)
    if not t["done_count"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "Задача ещё не отмечена")
    with eng.begin() as c:
        xp = repo.undo(c, task_id)
    return {"task": _task_out(eng, user, task_id), "xp": -xp}


@router.patch("/api/tasks/{task_id}", response_model=TaskOut)
def patch_task(task_id: UUID, body: TaskPatch, user: User, eng: Eng) -> dict:
    _task(eng, user, task_id)
    with eng.begin() as c:
        repo.set_my_difficulty(c, task_id, body.my_difficulty)
    return _task_out(eng, user, task_id)


# --- чат с помощником ----------------------------------------------------------------------


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=600)


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    text: str
    ops_applied: int


class ChatOut(BaseModel):
    messages: list[ChatMessage]
    applied: int = 0
    dropped: int = 0
    plan: PlanOut | None = None


@router.get("/api/goals/{goal_id}/chat", response_model=ChatOut)
def get_chat(goal_id: UUID, user: User, eng: Eng) -> dict:
    _goal(eng, user, goal_id)
    with eng.connect() as c:
        return {"messages": chat_repo.history(c, goal_id)}


@router.post("/api/goals/{goal_id}/chat", response_model=ChatOut)
def chat(goal_id: UUID, body: ChatIn, user: User, eng: Eng, ai: AI) -> dict:
    """Помощник отвечает и меняет план операциями: сложность, приоритет, правка, добавление, удаление,
    часы в день, выходные. Неверные операции отбрасываются."""
    goal = _goal(eng, user, goal_id)
    msg = body.message.strip()
    with eng.connect() as c:
        stages = repo.load_plan(c, goal_id)
        hist = chat_repo.history(c, goal_id, 6)
        profile = load_profile(c, user.id)
    if not stages:
        raise HTTPException(status.HTTP_409_CONFLICT, "Сначала выберите стратегию — тогда появится план")
    plan, alias = chat_repo.compact(goal, stages)
    out = agents.assistant(
        ai,
        plan,
        goal["hours_per_day"],
        goal["days_off"],
        [agents.ChatTurn(m["role"] == "user", m["text"]) for m in hist],
        msg,
        profile,
        agents.Caller(user.id, user.tier),
    )
    with eng.begin() as c:
        n = chat_repo.apply_ops(c, goal_id, out.ops, alias)
        chat_repo.add_message(c, goal_id, "user", msg)
        chat_repo.add_message(c, goal_id, "assistant", out.reply or "Готово.", n)
    with eng.connect() as c:
        messages = chat_repo.history(c, goal_id)
    return {
        "messages": messages,
        "applied": n,
        "dropped": out.dropped_ops,
        "plan": _plan_out(eng, _goal(eng, user, goal_id)),
    }


# --- план по дням ----------------------------------------------------------------------------


def _to_sched(t: dict) -> sch.Task:
    return sch.Task(
        id=str(t["id"]),
        minutes=t["minutes"],
        difficulty=t["effective_difficulty"],
        priority=t["priority"],
        trains=t["trains"],
        repeat=t["repeat"],
        gap=t["gap"],
        done_count=t["done_count"],
        is_done=t["is_done"],
        done_on=t["done_on"],
        sub=[_to_sched(u) for u in t.get("sub", [])],
    )


@router.get("/api/goals/{goal_id}/schedule", response_model=ScheduleOut)
def get_schedule(
    goal_id: UUID,
    user: User,
    eng: Eng,
    today: Annotated[date | None, Query(description="По умолчанию — сегодня у пользователя")] = None,
) -> dict:
    goal = _goal(eng, user, goal_id)
    day0 = today or user_today(eng, user)
    with eng.connect() as c:
        stages = repo.load_plan(c, goal_id)
    titles = {str(t["id"]): t for s in stages for t in s["tasks"]}
    titles.update({str(u["id"]): u for s in stages for t in s["tasks"] for u in t["sub"]})
    parents = {str(u["id"]): t for s in stages for t in s["tasks"] for u in t["sub"]}
    sc = sch.schedule(
        [sch.Stage([_to_sched(t) for t in s["tasks"]]) for s in stages], goal["hours_per_day"], goal["days_off"], day0
    )

    first = next((d for d in sc.days if d.date == day0), None)
    if first and first.items:  # запоминаем, что было в плане на сегодня: по этому считаются переносы
        with eng.begin() as c:
            repo.record_planned(c, goal_id, day0, [(UUID(x.task.id), x.k) for x in first.items])

    deadline = goal["created_at"].date() + timedelta(weeks=goal["weeks"])
    fits = sc.end <= deadline
    need = None
    if not fits and deadline > day0:
        workdays = sum(
            1
            for i in range((deadline - day0).days + 1)
            if sch.js_weekday(day0 + timedelta(days=i)) not in set(goal["days_off"])
        )
        need = math.ceil(sc.left / max(1, workdays) / 60 * 4) / 4

    def item(x: sch.Item) -> dict:
        t, p = titles[x.task.id], parents.get(x.task.id)
        return {
            "task_id": t["id"],
            "parent_id": p["id"] if p else None,
            "title": t["title"],
            "parent_title": p["title"] if p else None,
            "minutes": t["minutes"],
            "difficulty": t["effective_difficulty"],
            "instance_no": x.k,
            "repeat": t["repeat"],
            "trains": x.trains,
        }

    return {
        "today": day0,
        "cap": sc.cap,
        "left_minutes": sc.left,
        "end": sc.end,
        "deadline": deadline,
        "fits": fits,
        "need_hours_per_day": need,
        "done_today": [UUID(x.task.id) for x in sc.done_today],
        "days": [{"date": d.date, "used": d.used, "cap": d.cap, "items": [item(x) for x in d.items]} for d in sc.days],
    }
