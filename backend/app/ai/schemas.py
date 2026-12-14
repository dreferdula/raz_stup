"""Схемы ответов агентов.

Правило как в прототипе: мелкие ошибки модели исправляем сами, а не тратим повторный запрос.
Числа вне диапазона прижимаются к границе (оценка 15 -> 10, 600 минут -> 240), строки обрезаются,
неизвестная сложность становится "mid", лишние элементы списков отбрасываются.
Повтор запроса нужен, только если ответ не годится по сути: нет стратегий, нет этапов, пустой ответ.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, Field, TypeAdapter, ValidationError, field_validator, model_validator


def _clamp(lo: int, hi: int, default: int):
    def f(v: Any) -> int:
        try:
            x = round(float(v))
        except (TypeError, ValueError):
            return default
        return max(lo, min(hi, x))

    return BeforeValidator(f)


def _text(n: int):
    def f(v: Any) -> str:
        return "" if v is None else str(v).strip()[:n]

    return BeforeValidator(f)


def _diff(v: Any) -> str:
    v = str(v or "").strip().lower()
    return v if v in ("easy", "mid", "hard") else "mid"


def _bool(v: Any) -> bool:
    return v is True or str(v).strip().lower() in ("true", "1", "да", "yes")


Text = Annotated[str, _text(400)]
Short = Annotated[str, _text(80)]
Difficulty = Annotated[Literal["easy", "mid", "hard"], BeforeValidator(_diff)]
Flag = Annotated[bool, BeforeValidator(_bool)]


def _cut(items: Any, n: int) -> list:
    return list(items)[:n] if isinstance(items, list) else []


# --- Стратег ---------------------------------------------------------------------------------


class Strategy(BaseModel):
    name: Annotated[str, _text(60)] = "Стратегия"
    idea: Text = ""
    stages: list[Annotated[str, _text(40)]] = []
    weeks: Annotated[int, _clamp(1, 104, 0)] = 0  # 0 -> подставит сервер из параметров цели
    load: Annotated[int, _clamp(1, 3, 2)] = 2
    score: Annotated[int, _clamp(1, 10, 5)] = 5
    fit: Text = ""
    risk: Text = ""
    why: Annotated[str, _text(500)] = ""
    personal: Text = ""

    @field_validator("stages", mode="before")
    @classmethod
    def _stages(cls, v):
        return [s for s in _cut(v, 6) if str(s).strip()]

    @field_validator("name", mode="after")
    @classmethod
    def _name(cls, v):
        return v or "Стратегия"


class StrategistOut(BaseModel):
    warning: Text = ""
    strategies: list[Strategy] = Field(min_length=1)

    @field_validator("strategies", mode="before")
    @classmethod
    def _four(cls, v):
        return _cut(v, 4)


# --- Планировщик -----------------------------------------------------------------------------


class PlanTask(BaseModel):
    title: Annotated[str, _text(160)] = Field(min_length=1)
    minutes: Annotated[int, _clamp(5, 240, 30)] = 30
    repeat: Annotated[int, _clamp(0, 60, 0)] = 0
    gap: Annotated[int, _clamp(1, 14, 7)] = 7
    impact: Annotated[int, _clamp(1, 10, 5)] = 5
    impactWhy: Text = ""
    difficulty: Difficulty = "mid"
    priority: Annotated[int, _clamp(1, 3, 2)] = 2
    why: Text = ""
    done: Text = ""
    personal: Text = ""
    trains: Short = ""
    uses: Short = ""


class PlanStage(BaseModel):
    title: Annotated[str, _text(120)] = Field(min_length=1)
    goal: Text = ""
    tasks: list[PlanTask] = Field(min_length=1)

    @field_validator("tasks", mode="before")
    @classmethod
    def _tasks(cls, v):
        return _cut(v, 8)


class PlannerOut(BaseModel):
    summary: Annotated[str, _text(800)] = ""
    stages: list[PlanStage] = Field(min_length=1)

    @field_validator("stages", mode="before")
    @classmethod
    def _stages(cls, v):
        return _cut(v, 6)


# --- Декомпозитор ----------------------------------------------------------------------------

ICONS = (
    "write",
    "call",
    "message",
    "mail",
    "read",
    "search",
    "list",
    "calendar",
    "code",
    "design",
    "money",
    "people",
    "idea",
    "video",
    "study",
    "run",
    "chart",
    "check",
)


def _icon(v: Any) -> str:
    v = str(v or "").strip().lower()
    return v if v in ICONS else "check"


def _fmt(v: Any) -> str:
    v = str(v or "").strip().lower()
    return v if v in ("checklist", "flow", "map") else "checklist"


class Branch(BaseModel):
    label: Annotated[str, _text(40)] = Field(alias="if", min_length=1)
    go: int = Field(ge=1, le=6)

    model_config = {"populate_by_name": True}


class Step(BaseModel):
    title: Annotated[str, _text(160)] = Field(min_length=1)
    minutes: Annotated[int, _clamp(5, 240, 15)] = 15
    difficulty: Difficulty = "easy"
    done: Text = ""
    if_then: Annotated[str, _text(200)] = ""
    branches: list[Branch] = []
    icon: Annotated[str, BeforeValidator(_icon)] = "check"
    say: Annotated[str, _text(300)] = ""

    @field_validator("branches", mode="before")
    @classmethod
    def _keep_valid(cls, v):
        out = []
        for b in _cut(v, 3):
            try:
                out.append(Branch.model_validate(b))
            except ValidationError:
                pass
        return out


class MapBranch(BaseModel):
    title: Annotated[str, _text(40)] = Field(min_length=1)
    items: list[Annotated[str, _text(40)]] = []

    @field_validator("items", mode="before")
    @classmethod
    def _items(cls, v):
        return [x for x in _cut(v, 4) if str(x).strip()]


class MindMap(BaseModel):
    center: Annotated[str, _text(60)] = Field(min_length=1)
    branches: list[MapBranch] = Field(min_length=2)

    @field_validator("branches", mode="before")
    @classmethod
    def _six(cls, v):
        out = []
        for b in _cut(v, 6):
            try:
                out.append(MapBranch.model_validate(b))
            except ValidationError:
                pass
        return out


class DecomposerOut(BaseModel):
    atomic: Flag = False
    tip: Text = ""
    format: Annotated[Literal["checklist", "flow", "map"], BeforeValidator(_fmt)] = "checklist"
    format_why: Annotated[str, _text(120)] = ""
    steps: list[Step] = []
    map: MindMap | None = None

    @field_validator("steps", mode="before")
    @classmethod
    def _six(cls, v):
        return _cut(v, 6)

    @field_validator("map", mode="before")
    @classmethod
    def _map(cls, v):
        # кривая карта не должна ломать весь ответ: без неё просто покажем чек-лист
        if not isinstance(v, dict):
            return None
        try:
            return MindMap.model_validate(v)
        except ValidationError:
            return None

    @model_validator(mode="after")
    def _consistent(self):
        if not self.atomic and len(self.steps) < 2:
            raise ValueError("если задача не атомарная, нужно 2–6 шагов")
        n = len(self.steps)
        for st in self.steps:
            st.branches = [b for b in st.branches if b.go <= n]
        if self.format == "map" and self.map is None:
            self.format = "checklist"
        if self.format == "flow" and not any(st.branches for st in self.steps):
            self.format = "checklist"
        if self.format != "map":
            self.map = None
        return self


# --- Профайлер -------------------------------------------------------------------------------


def _items(v: Any) -> list[str]:
    seen, out = set(), []
    for x in _cut(v, 8):
        s = str(x).strip()[:80]
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return out


Items = Annotated[list[str], BeforeValidator(_items)]


class ProfilerOut(BaseModel):
    summary: Annotated[str, _text(400)] = ""
    strengths: Items = []
    weaknesses: Items = []
    hard: Items = []
    easy: Items = []
    unfinished: Items = []
    style: Items = []
    motivators: Items = []
    blockers: Items = []


# --- Интервьюер ------------------------------------------------------------------------------


class InterviewerOut(BaseModel):
    clear: Flag = True
    followup: Annotated[str, _text(200)] = ""

    @model_validator(mode="after")
    def _no_followup_when_clear(self):
        if self.clear:
            self.followup = ""
        return self


# --- Помощник --------------------------------------------------------------------------------

Id = Annotated[str, _text(40)]


class SetDifficulty(BaseModel):
    op: Literal["set_difficulty"]
    id: Id
    value: Literal["easy", "mid", "hard"]


class SetPriority(BaseModel):
    op: Literal["set_priority"]
    id: Id
    value: int = Field(ge=1, le=3)


class EditTask(BaseModel):
    op: Literal["edit_task"]
    id: Id
    title: Annotated[str, _text(160)] | None = None
    minutes: Annotated[int, _clamp(5, 240, 30)] | None = None
    repeat: Annotated[int, _clamp(0, 60, 0)] | None = None
    gap: Annotated[int, _clamp(1, 14, 7)] | None = None


class AddTask(BaseModel):
    op: Literal["add_task"]
    stage: Id
    title: Annotated[str, _text(160)] = Field(min_length=1)
    minutes: Annotated[int, _clamp(5, 240, 30)] = 30
    impact: Annotated[int, _clamp(1, 10, 5)] = 5
    difficulty: Difficulty = "mid"
    priority: Annotated[int, _clamp(1, 3, 2)] = 2
    why: Text = ""
    done: Text = ""


class RemoveTask(BaseModel):
    op: Literal["remove_task"]
    id: Id


class SetHours(BaseModel):
    op: Literal["set_hours"]
    value: float = Field(gt=0, le=12)


class SetDaysOff(BaseModel):
    op: Literal["set_days_off"]
    value: list[int]

    @field_validator("value", mode="before")
    @classmethod
    def _days(cls, v):
        days = sorted({int(d) for d in _cut(v, 7) if str(d).lstrip("-").isdigit() and 0 <= int(d) <= 6})
        if len(days) >= 7:
            raise ValueError("нельзя сделать выходными все 7 дней")
        return days


Op = Annotated[
    SetDifficulty | SetPriority | EditTask | AddTask | RemoveTask | SetHours | SetDaysOff,
    Field(discriminator="op"),
]
_op = TypeAdapter(Op)


class AssistantOut(BaseModel):
    reply: Annotated[str, _text(800)] = Field(min_length=1)
    ops: list[Op] = []
    dropped_ops: int = 0  # сколько операций модели отброшено как некорректные

    @classmethod
    def model_validate(cls, obj, **kw):  # type: ignore[override]
        # некорректные операции не ломают ответ: отбрасываем по одной, как в прототипе
        if isinstance(obj, dict):
            good, bad = [], 0
            for raw in _cut(obj.get("ops"), 10):
                try:
                    good.append(_op.validate_python(raw))
                except ValidationError:
                    bad += 1
            obj = {**obj, "ops": good, "dropped_ops": bad}
        return super().model_validate(obj, **kw)
