"""Данные, которые подставляются в промпты: профиль, параметры цели, вопросы интервью.

Перенесено из прототипа (profBlock, profSource, IQ, glevel) без изменения смысла.
"""

import math
import re
from dataclasses import dataclass, field

PROFILE_FIELDS = [
    ("strengths", "Сильные стороны"),
    ("weaknesses", "Слабые стороны"),
    ("hard", "Тяжело даются задачи"),
    ("easy", "Легко даются задачи"),
    ("unfinished", "Часто не доделывает"),
    ("style", "Как ему лучше работается"),
    ("motivators", "Что мотивирует"),
    ("blockers", "Что сбивает с плана"),
]

# пороги выполненных задач-тренировок для уровней роста 1..5
GROWTH_THRESHOLDS = [0, 3, 7, 12, 20]


def growth_level(n: int) -> int:
    return sum(1 for x in GROWTH_THRESHOLDS if n >= x)


@dataclass
class Profile:
    summary: str = ""
    about: str = ""
    strengths: list[str] = field(default_factory=list)
    weaknesses: list[str] = field(default_factory=list)
    hard: list[str] = field(default_factory=list)
    easy: list[str] = field(default_factory=list)
    unfinished: list[str] = field(default_factory=list)
    style: list[str] = field(default_factory=list)
    motivators: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    # слабая сторона (как в профиле) -> сколько задач-тренировок по ней выполнено
    growth: dict[str, int] = field(default_factory=dict)


def profile_block(p: Profile | None) -> str:
    if p is None:
        return "Профиль человека: не заполнен."
    lines = []
    if p.summary:
        lines.append(f"- Кратко: {p.summary}")
    for key, label in PROFILE_FIELDS:
        items = getattr(p, key)
        if items:
            lines.append(f"- {label}: {'; '.join(items)}")
    grown = [(k, n) for k, n in p.growth.items() if n >= 3]
    if grown:
        levels = "; ".join(f"«{k.lower()}» — уровень {growth_level(n)} из 5" for k, n in grown)
        lines.append(
            "- Прогресс по слабым сторонам (учитывай при выборе размера задач, "
            f"в названиях задач не упоминай): {levels}"
        )
    if not lines and p.about.strip():
        lines.append(f"- О себе своими словами: {p.about.strip()[:1500]}")
    if not lines:
        return "Профиль человека: не заполнен."
    return "Профиль человека (опирайся на него и не выдумывай того, чего здесь нет):\n" + "\n".join(lines)


def hours(h: float) -> str:
    """1.5 -> «1,5», 2.0 -> «2» — как в прототипе."""
    return f"{h:g}".replace(".", ",")


@dataclass
class GoalContext:
    title: str
    weeks: int
    hours_per_day: float
    level: str
    hard_text: str = ""

    def values(self) -> dict:
        return {
            "goal": self.title,
            "weeks": self.weeks,
            "hours": hours(self.hours_per_day),
            "level": self.level,
            "hard": self.hard_text or "не указано",
        }


INTERVIEW_QUESTIONS = [
    "Чем вы сейчас занимаетесь: учёба, работа, свои проекты? Сколько часов в неделю реально свободно под цели?",
    "Какая цель для вас сейчас самая важная и почему именно она?",
    "В чём вы сильны? Что у вас получается лучше, чем у большинства знакомых?",
    "Какие задачи вы делаете легко и даже с удовольствием?",
    "Какие задачи вы откладываете дольше всего? Вспомните 2–3 случая за последний месяц.",
    "Где вам не хватает знаний или навыков для вашей цели?",
    "Вспомните дело, которое вы начали и бросили. На каком этапе и почему это произошло?",
    "Что чаще всего сбивает вас с плана?",
    "Когда и где вам лучше всего работается?",
    "Что мотивирует вас сильнее всего?",
    "Как вы обычно реагируете на сложную незнакомую задачу?",
    "Что ещё стоит знать о вас, чтобы план был реалистичным?",
]


# подсказки под вопросами: человек должен понимать, что чем конкретнее ответ, тем точнее план
INTERVIEW_HINTS = [
    "Например: «Учусь на втором курсе, по вечерам подрабатываю. Свободно 8–10 часов в неделю, в основном в выходные».",
    "Опишите, что изменится, когда вы её достигнете. Чем конкретнее, тем точнее план.",
    "Приведите 2–3 примера: «быстро разбираюсь в новых программах — Figma освоил за вечер».",
    "Например: «люблю всё, где можно что-то придумать и собрать своими руками».",
    "Например: «неделю не мог написать преподавателю», «третий раз переношу звонок клиенту».",
    "Например: маркетинг, продажи, финансы, публичные выступления, программирование.",
    "Важен момент, а не оценка себя: «бросил, когда закончилась новизна и началась рутина».",
    "Соцсети, усталость, страх ошибки, желание сделать идеально, чужие просьбы — что из этого про вас?",
    "Время дня, место, тишина или музыка, одному или с людьми.",
    "Видимый прогресс, дедлайн, деньги, признание, соревнование, чувство долга?",
    "Сразу пробуете, долго изучаете, ждёте вдохновения, просите помощи, откладываете?",
    "Например: «по четвергам смены до ночи», «в мае сессия», «плохо переношу жёсткие дедлайны».",
]

_CONCRETE = re.compile(r"например|когда|недавно|последн|случа|вчера|недел|месяц", re.IGNORECASE)


def clarity(answer: str) -> int:
    """Насколько ответ конкретный, 0–100. Как clarity() в прототипе: слова, цифры, примеры и время."""
    words = len(answer.split())
    v = min(70, words * 2.5)
    if re.search(r"\d", answer):
        v += 15
    if _CONCRETE.search(answer):
        v += 15
    return min(100, math.floor(v + 0.5))  # Math.round из JS, а не банковское округление Python


@dataclass
class InterviewAnswer:
    question_no: int  # 1..12
    answer: str
    followup_q: str = ""
    followup_a: str = ""


def profile_source(answers: list[InterviewAnswer], about: str = "") -> str:
    """Материал для Профайлера: ответы интервью с уточнениями и рассказ о себе."""
    parts = []
    qa = []
    for a in sorted(answers, key=lambda x: x.question_no):
        if not a.answer.strip():
            continue
        block = f"Вопрос {a.question_no}: {INTERVIEW_QUESTIONS[a.question_no - 1]}\nОтвет: {a.answer.strip()}"
        if a.followup_q and a.followup_a.strip():
            block += f"\nУточнение: {a.followup_q}\nОтвет: {a.followup_a.strip()}"
        qa.append(block)
    if qa:
        parts.append("Интервью:\n" + "\n\n".join(qa))
    if about.strip():
        parts.append("Рассказ своими словами:\n«" + about.strip() + "»")
    return "\n\n".join(parts)
