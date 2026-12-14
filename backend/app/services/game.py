"""Игровая система: опыт, уровни, достижения (сильные стороны) и предупреждения «!» (слабые стороны).

Перенос evaluate() из прототипа. Функция чистая: на вход — события выполнения, план цели,
что было запланировано по дням и что человек уже видел; на выход — новые окна.
Каждое достижение и каждое предупреждение показывается один раз: их коды хранятся в базе.
"""

import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta

XP = {"easy": 10, "mid": 20, "hard": 40}
TRAINS_BONUS = 15
GROWTH_THRESHOLDS = [0, 3, 7, 12, 20]

# (код, название, описание, условие по статистике)
ACHIEVEMENTS = [
    ("first", "Первый шаг", "Выполнена первая задача", lambda s: s.n >= 1),
    ("streak3", "Три дня подряд", "Хотя бы одна задача в день три дня подряд", lambda s: s.streak >= 3),
    ("streak7", "Неделя без пропусков", "7 дней подряд с выполненными задачами", lambda s: s.streak >= 7),
    ("streak14", "Две недели в строю", "14 дней подряд с выполненными задачами", lambda s: s.streak >= 14),
    ("streak30", "Месяц дисциплины", "30 дней подряд с выполненными задачами", lambda s: s.streak >= 30),
    ("hard1", "Смелый старт", "Сделана первая сложная задача", lambda s: s.hard >= 1),
    ("hard5", "Сложное — не страшно", "Сделано 5 сложных задач", lambda s: s.hard >= 5),
    ("hard15", "Укротитель сложного", "Сделано 15 сложных задач", lambda s: s.hard >= 15),
    ("ontime10", "Точно по плану", "10 задач сделаны в тот день, на который были запланированы", lambda s: s.on >= 10),
    ("ontime30", "Человек-график", "30 задач сделаны в запланированный день", lambda s: s.on >= 30),
    ("uses5", "Опора на сильное", "5 задач, где вы опирались на свои сильные стороны", lambda s: s.uses >= 5),
]


def level_of(xp: int) -> int:
    return math.floor(math.sqrt(max(0, xp) / 25)) + 1


def level_floor(level: int) -> int:
    return 25 * (level - 1) ** 2


def growth_level(n: int) -> int:
    return sum(1 for x in GROWTH_THRESHOLDS if n >= x)


def week_key(d: date) -> str:
    """Неделя месяца, как в прототипе: 2026-12-1 — дни 8–14 декабря."""
    return f"{d:%Y-%m}-{(d.day - 1) // 7}"


@dataclass
class Event:
    """Одно выполнение задачи (или одного повтора)."""

    task_id: str
    k: int
    day: date
    difficulty: str
    trains: str = ""
    uses: str = ""
    on_time: bool = False


@dataclass
class TaskView:
    id: str
    title: str
    is_done: bool
    difficulty: str
    is_step: bool = False
    repeat: int = 0


@dataclass
class StageView:
    id: str
    title: str
    tasks: list[TaskView]  # только задачи верхнего уровня


@dataclass
class GoalView:
    id: str
    title: str
    stages: list[StageView]
    all_tasks: dict[str, TaskView]  # включая шаги


@dataclass
class Popup:
    kind: str  # ach | warn
    code: str
    title: str
    text: str
    xp: int = 0
    actions: list[dict] = field(default_factory=list)


@dataclass
class Stats:
    n: int
    streak: int
    hard: int
    on: int
    uses: int
    pct: float


def stats(events: list[Event], goal: GoalView, today: date) -> Stats:
    days = {e.day for e in events}
    d, streak = today, 0
    if d not in days:
        d -= timedelta(days=1)
    while d in days:
        streak += 1
        d -= timedelta(days=1)
    top = [t for s in goal.stages for t in s.tasks]
    pct = sum(t.is_done for t in top) / len(top) * 100 if top else 0
    return Stats(
        n=len(events),
        streak=streak,
        hard=sum(e.difficulty == "hard" for e in events),
        on=sum(e.on_time for e in events),
        uses=sum(bool(e.uses) for e in events),
        pct=pct,
    )


def _short(title: str) -> str:
    return title if len(title) <= 60 else title[:58] + "…"


def evaluate(
    events: list[Event],
    goal: GoalView,
    planned: dict[date, list[tuple[str, int]]],
    earned: set[str],
    seen: set[str],
    today: date,
    unfinished: str = "",
) -> list[Popup]:
    """events — все выполнения пользователя; planned — что стояло в плане этой цели по дням."""
    out: list[Popup] = []
    st = stats(events, goal, today)
    wk = week_key(today)

    def ach(code: str, title: str, text: str, xp: int = 30) -> None:
        if code not in earned:
            earned.add(code)
            out.append(Popup("ach", code, title, text, xp))

    def once(code: str, kind: str, title: str, text: str, actions: list[dict]) -> None:
        if code not in seen:
            seen.add(code)
            out.append(Popup(kind, code, title, text, 0, actions))

    # --- достижения: сильные стороны
    for code, title, text, cond in ACHIEVEMENTS:
        if cond(st):
            ach(code, title, text)
    g = goal.title[:40]
    if st.pct >= 50:
        ach(f"half-{goal.id}", "Половина пути", f"Выполнена половина плана «{g}»", 50)
    if st.pct >= 100:
        ach(f"full-{goal.id}", "План выполнен", f"Все задачи плана «{g}» сделаны", 100)
    for s in goal.stages:
        if s.tasks and all(t.is_done for t in s.tasks):
            ach(f"stage-{goal.id}-{s.id}", f"Этап «{s.title}» пройден", "Ещё одна ступень позади.", 50)
    grown = Counter(e.trains.lower() for e in events if e.trains)
    for weak, n in grown.items():
        lv = growth_level(n)
        if lv >= 2:
            text = (
                "То, что раньше давалось тяжело, получается всё увереннее."
                if lv < 5
                else "Это больше не слабая сторона."
            )
            ach(f"grow-{weak}-{lv}", f"«{weak}» — уровень {lv} из 5", text, 20 * lv)
        if lv >= 5:
            once(
                f"move-{weak}",
                "ach",
                f"«{weak}» теперь ваша сильная сторона",
                "Перенести в сильные стороны профиля?",
                [{"act": "move_to_strengths", "label": "Перенести", "value": weak}],
            )

    # --- предупреждения: слабые стороны
    done_at: dict[tuple[str, int], date] = {}
    for e in events:
        key = (e.task_id, e.k)
        if key not in done_at or done_at[key] > e.day:
            done_at[key] = e.day
    slips = [
        (d, tid)
        for d in sorted(x for x in planned if x < today)
        for tid, k in planned[d]
        if (done := done_at.get((tid, k))) is None or done > d
    ]
    week_ago = today - timedelta(days=7)
    s7 = [(d, tid) for d, tid in slips if d >= week_ago]
    for tid, n in Counter(tid for _, tid in s7).items():
        t = goal.all_tasks.get(tid)
        if n >= 2 and t and not t.is_done:
            acts = [{"act": "open_task", "label": "Открыть задачу", "value": tid}]
            if not t.is_step and not t.repeat:
                acts.insert(0, {"act": "split_task", "label": "Разбить на шаги", "value": tid})
            once(
                f"stuck-{tid}-{4 if n >= 4 else 2}",
                "warn",
                f"«{_short(t.title)}» переносится уже {n} дн.",
                "Так бывает, когда задача кажется большой или непонятной. Начните с первого шага на 5 минут.",
                acts,
            )
    if len(s7) >= 3:
        once(
            f"slip7-{wk}",
            "warn",
            f"За неделю перенесено задач: {len(s7)}",
            "Похоже, откладывание стало закономерностью. Добавить это в профиль, чтобы план подстроился?",
            [{"act": "add_weakness", "label": "Добавить в профиль", "value": "часто откладывает задачи"}],
        )
    hard_slips = sum(1 for _, tid in s7 if (t := goal.all_tasks.get(tid)) and t.difficulty == "hard")
    if hard_slips >= 2 and hard_slips / max(1, len(s7)) >= 0.5:
        once(
            f"hard-{wk}",
            "warn",
            "Сложные задачи откладываются чаще остальных",
            "Они будут стоять первыми в дне, пока свежая голова, и дробиться мельче. Добавить в профиль?",
            [{"act": "add_weakness", "label": "Добавить в профиль", "value": "откладывает сложные задачи"}],
        )
    last3 = [today - timedelta(days=n) for n in (1, 2, 3)]
    done_days = {e.day for e in events}
    if all(planned.get(d) and d not in done_days for d in last3):
        start = (
            f"Вы писали о себе: «{unfinished}». Похоже, это тот самый момент. "
            if unfinished
            else ("Именно в такие дни цели чаще всего бросают. ")
        )
        once(
            f"stall-{today.isoformat()}",
            "warn",
            "3 дня без выполненных задач",
            start + "Сделайте сегодня одну задачу на 5–15 минут — и серия начнётся заново.",
            [{"act": "show_today", "label": "Задачи на сегодня", "value": ""}],
        )
    return out
