"""Расписание задач по дням. Перенос schedule() из прототипа один в один.

ИИ решает, ЧТО делать (этапы и задачи), этот код решает, КОГДА. Правила:
- задачи идут строго в порядке плана: этап за этапом, внутри этапа — как их расставил Планировщик.
  Если следующая задача не влезает в день, день закрывается: задачи не перескакивают друг друга
  (юзабилити-тест, У1: перестановки по сложности и приоритету сбивали с толку);
- в день не больше выбранного времени; первая задача дня встаёт, даже если она длиннее;
- не больше одной сложной задачи в день; сложность видна цветом, порядок она не меняет;
- выходные пропускаются;
- повторяющиеся задачи возвращаются через заданное число дней; обычная задача может встать
  в день, где пока только повторы, даже с небольшим перебором, иначе привычки блокировали бы её.
"""

from dataclasses import dataclass, field, replace
from datetime import date, timedelta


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
    order: int = 0  # место задачи в плане

    @property
    def trains(self) -> str:
        """Какую слабую сторону прокачивает задача (у шага — от родителя); нужно игре и журналу."""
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
    """Задачи в порядке плана; подзадачи встают на место родителя."""
    out: list[Item] = []
    for si, s in enumerate(stages):
        for t in s.tasks:
            for u in t.sub or [t]:
                out.append(Item(u, si, parent=t if t.sub else None, order=len(out)))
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

        # строго по порядку плана: следующая задача не влезает — день закрыт
        while q and day.used < cap and day.fits_q(q[0]):
            x = q.pop(0)
            day.put(x)
            if x.task.repeat and x.k + 1 < x.task.repeat:
                rec.append(replace(x, k=x.k + 1, next_date=d + timedelta(days=x.task.gap), rec=True))

        items = day.items
        if items or d == today:
            items.sort(key=lambda x: x.order)
            days.append(Day(d, items, day.used, cap))
        d += timedelta(days=1)

    last = next((x.date for x in reversed(days) if x.items), today)
    return Schedule(days, done_today, cap, left, last)
