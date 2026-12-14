"""Расписание задач по дням. Перенос schedule() из прототипа один в один.

ИИ решает, ЧТО делать (этапы и задачи), этот код решает, КОГДА. Правила:
- в день не больше выбранного времени; первая задача дня встаёт, даже если она длиннее;
- не больше одной сложной задачи в день, в дне сложные идут первыми;
- выходные пропускаются;
- смотрим вперёд не дальше 4 задач и только в пределах текущего этапа, чтобы не перескакивать этапы;
- повторяющиеся задачи возвращаются через заданное число дней; обычная задача может встать
  в день, где пока только повторы, даже с небольшим перебором, иначе привычки блокировали бы её;
- «сэндвич»: задача, которая тренирует слабую сторону, не ставится первой в дне.
"""

from dataclasses import dataclass, field, replace
from datetime import date, timedelta

RANK = {"hard": 0, "mid": 1, "easy": 2}


@dataclass
class Task:
    id: str
    minutes: int
    difficulty: str = "mid"  # уже с учётом «для меня это»
    priority: int = 2
    trains: str = ""
    repeat: int = 0
    gap: int = 7
    done_count: int = 0  # для повторяющихся
    is_done: bool = False  # для разовых
    done_on: date | None = None
    sub: list["Task"] = field(default_factory=list)


@dataclass
class Stage:
    tasks: list[Task]


@dataclass
class Item:
    task: Task
    stage_index: int
    k: int = 0  # номер повтора
    parent: Task | None = None
    next_date: date | None = None
    rec: bool = False

    @property
    def trains(self) -> str:
        return self.task.trains or (self.parent.trains if self.parent else "")


@dataclass
class Day:
    date: date
    items: list[Item]
    used: int
    cap: int


@dataclass
class Schedule:
    days: list[Day]
    done_today: list[Item]
    cap: int
    left: int  # минут осталось всего
    end: date


def js_weekday(d: date) -> int:
    """0 = воскресенье … 6 = суббота, как getDay() в JavaScript и days_off в базе."""
    return (d.weekday() + 1) % 7


def leaves(stages: list[Stage]) -> list[Item]:
    out = []
    for si, s in enumerate(stages):
        for t in sorted(s.tasks, key=lambda t: t.priority or 2):  # sorted устойчив, как sort в JS
            if t.sub:
                out += [Item(u, si, parent=t) for u in t.sub]
            else:
                out.append(Item(t, si))
    return out


class _DayBuilder:
    def __init__(self, cap: int):
        self.cap, self.items, self.used, self.hard = cap, [], 0, 0

    def _hard_ok(self, x: Item) -> bool:
        return not (x.task.difficulty == "hard" and self.hard >= 1)

    def fits(self, x: Item) -> bool:
        return (self.used + x.task.minutes <= self.cap or not self.items) and self._hard_ok(x)

    def fits_q(self, x: Item) -> bool:
        only_repeats = not any(not y.rec for y in self.items)
        return (self.used + x.task.minutes <= self.cap or only_repeats) and self._hard_ok(x)

    def put(self, x: Item) -> None:
        self.items.append(x)
        self.used += x.task.minutes
        if x.task.difficulty == "hard":
            self.hard += 1


def schedule(stages: list[Stage], hours_per_day: float, days_off: list[int], today: date) -> Schedule:
    cap = round((hours_per_day or 1) * 60)
    off = set(days_off)
    all_items = leaves(stages)
    q = [
        replace(x, k=x.task.done_count if x.task.repeat else 0)
        for x in all_items
        if (x.task.done_count < x.task.repeat if x.task.repeat else not x.task.is_done)
    ]
    done_today = [x for x in all_items if not x.task.repeat and x.task.is_done and x.task.done_on == today]
    left = sum((x.task.repeat - x.k) * x.task.minutes if x.task.repeat else x.task.minutes for x in q)
    rec: list[Item] = []
    days: list[Day] = []
    d, guard = today, 0

    while (q or rec) and guard < 400:
        guard += 1
        if js_weekday(d) in off and len(off) < 7:
            d += timedelta(days=1)
            continue
        day = _DayBuilder(cap)

        i = 0
        while i < len(rec):
            r = rec[i]
            if r.next_date <= d and day.fits(r):
                day.put(r)
                rec.pop(i)
                if r.k + 1 < r.task.repeat:
                    rec.append(replace(r, k=r.k + 1, next_date=d + timedelta(days=r.task.gap)))
            else:
                i += 1

        i = 0
        while i < len(q) and i < 4 and day.used < cap:
            x = q[i]
            if i > 0 and x.stage_index != q[0].stage_index:
                break
            if day.fits_q(x):
                day.put(x)
                q.pop(i)
                if x.task.repeat and x.k + 1 < x.task.repeat:
                    rec.append(replace(x, k=x.k + 1, next_date=d + timedelta(days=x.task.gap), rec=True))
            else:
                i += 1

        items = day.items
        if items or d == today:
            items.sort(key=lambda x: RANK.get(x.task.difficulty, 1))
            if len(items) > 1 and items[0].trains:
                j = next((n for n, x in enumerate(items) if not x.trains), -1)
                if j > 0:
                    w = items.pop(0)
                    items.insert(j, w)
            days.append(Day(d, items, day.used, cap))
        d += timedelta(days=1)

    last = next((x.date for x in reversed(days) if x.items), today)
    return Schedule(days, done_today, cap, left, last)
