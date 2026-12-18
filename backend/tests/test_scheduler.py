"""Задача #7: планировщик по дням на сервере.

Главная проверка — сверка с прототипом: на сотнях случайных планов Python-версия должна
расставлять задачи по дням ровно так же, как schedule() из frontend/index.html.
"""

import json
import random
import re
import shutil
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.services.scheduler import Stage, Task, js_weekday, schedule

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "index.html"
MON = date(2026, 12, 14)  # понедельник


def t(id, minutes=30, diff="mid", **kw):
    return Task(id=id, minutes=minutes, difficulty=diff, **kw)


def plan_ids(sc):
    return [(d.date.isoformat(), [(x.task.id, x.k) for x in d.items]) for d in sc.days]


# --- правила на понятных примерах ------------------------------------------------------------


def test_js_weekday():
    assert [js_weekday(MON + timedelta(days=i)) for i in range(7)] == [1, 2, 3, 4, 5, 6, 0]


def test_daily_capacity_and_first_long_task():
    sc = schedule([Stage([t("a", 50), t("b", 50), t("c", 200)])], 1.0, [], MON)
    assert plan_ids(sc)[:3] == [("2026-12-14", [("a", 0)]), ("2026-12-15", [("b", 0)]), ("2026-12-16", [("c", 0)])]


def test_one_hard_task_per_day_in_plan_order():
    # сложность не переставляет задачи: e идёт первой, как в плане; вторая сложная — на следующий день
    sc = schedule([Stage([t("e", 20, "easy"), t("h1", 20, "hard"), t("h2", 20, "hard")])], 2, [], MON)
    assert plan_ids(sc)[0][1] == [("e", 0), ("h1", 0)]
    assert plan_ids(sc)[1][1] == [("h2", 0)]


def test_tasks_never_overtake_each_other():
    """Юзабилити-тест, У1: задачи в «По дням» шли не в порядке плана и сбивали с толку.
    Теперь ни приоритет, ни сложность, ни свободное место в дне не меняют порядок."""
    stage = Stage([t("a", 40, priority=3), t("b", 40, "hard", priority=1), t("c", 10, priority=1), t("d", 30, "easy")])
    sc = schedule([stage], 1, [], MON)
    order = [i for _, items in plan_ids(sc) for i, _ in items]
    assert order == ["a", "b", "c", "d"]
    # c (10 мин) влезла бы в первый день после a, но не обгоняет b
    assert plan_ids(sc)[0][1] == [("a", 0)]


def test_days_off_skipped():
    sc = schedule([Stage([t("a"), t("b", 60), t("c", 60)])], 1, [2, 3], MON)  # вт и ср выходные
    assert [d for d, _ in plan_ids(sc)] == ["2026-12-14", "2026-12-17", "2026-12-18"]


def test_no_jumping_over_unfinished_stage():
    # a2 не влезает в первый день; b из следующего этапа влез бы, но обгонять задачи нельзя
    sc = schedule([Stage([t("a", 40), t("a2", 40)]), Stage([t("b", 10)])], 1, [], MON)
    assert plan_ids(sc)[0][1] == [("a", 0)]
    assert plan_ids(sc)[1][1] == [("a2", 0), ("b", 0)]


def test_repeating_task_returns_after_gap():
    sc = schedule([Stage([t("r", 20, repeat=3, gap=2), t("x", 30), t("y", 30)])], 1, [], MON)
    days = dict(plan_ids(sc))
    assert ("r", 0) in days["2026-12-14"] and ("r", 1) in days["2026-12-16"] and ("r", 2) in days["2026-12-18"]


def test_day_items_follow_plan_even_with_repeats():
    # повтор привычки из начала плана стоит в дне раньше задачи, которая в плане ниже
    sc = schedule([Stage([t("r", 10, repeat=2, gap=1), t("x", 20), t("y", 20)])], 1, [], MON)
    assert plan_ids(sc)[1][1][0] == ("r", 1)


def test_subtasks_replace_parent_and_done_are_skipped():
    parent = t("p", 60, sub=[t("s1", 10, is_done=True, done_on=MON), t("s2", 20)])
    sc = schedule([Stage([parent])], 1, [], MON)
    assert plan_ids(sc) == [("2026-12-14", [("s2", 0)])]
    assert [x.task.id for x in sc.done_today] == ["s1"]
    assert sc.left == 20


# --- сверка с прототипом ---------------------------------------------------------------------


def random_plan(rnd: random.Random):
    n = 0

    def task(sub_ok=True):
        nonlocal n
        n += 1
        repeat = rnd.choice([0, 0, 0, 0, rnd.randint(2, 6)])
        diff = rnd.choice(["easy", "mid", "mid", "hard"])
        my = rnd.choice([None, None, None, "easy", "hard"])
        js = {
            "id": f"t{n}",
            "minutes": rnd.choice([10, 15, 20, 30, 45, 60, 90, 120, 180]),
            "difficulty": diff,
            "my": my,
            "priority": rnd.randint(1, 3),
            "trains": rnd.choice(["", "", "", "маркетинг"]),
            "repeat": repeat,
            "gap": rnd.randint(1, 7),
            "doneCount": rnd.randint(0, repeat - 1) if repeat else 0,
            "isDone": (not repeat) and rnd.random() < 0.2,
        }
        js["doneAt"] = "2026-12-14" if js["isDone"] and rnd.random() < 0.5 else ("2026-12-10" if js["isDone"] else None)
        if sub_ok and not repeat and rnd.random() < 0.25:
            js["sub"] = [task(False) for _ in range(rnd.randint(2, 4))]
            js["isDone"] = False
        return js

    return {
        "ctx": {"hours": rnd.choice([0.5, 1, 1.5, 2, 3])},
        "off": rnd.sample(range(7), rnd.choice([0, 0, 1, 2, 3])),
        "stages": [{"tasks": [task() for _ in range(rnd.randint(1, 6))]} for _ in range(rnd.randint(1, 5))],
    }


def to_py(js_task) -> Task:
    return Task(
        id=js_task["id"],
        minutes=js_task["minutes"],
        difficulty=js_task["my"] or js_task["difficulty"],
        priority=js_task["priority"],
        trains=js_task["trains"],
        repeat=js_task["repeat"],
        gap=js_task["gap"],
        done_count=js_task["doneCount"],
        is_done=js_task["isDone"],
        done_on=date.fromisoformat(js_task["doneAt"]) if js_task["doneAt"] else None,
        sub=[to_py(u) for u in js_task.get("sub", [])],
    )


def js_harness() -> str:
    src = FRONT.read_text(encoding="utf-8")

    def grab(start, end):
        a = src.index(start)
        return src[a : src.index(end, a)]

    parts = [
        grab("const day0=", "\n"),
        grab("const addD=", "\n"),
        grab("const key=", "\n"),
        grab("const diffOf=", "\n"),
        grab("function leaves(p)", "\n"),
        grab("function schedule(p){", "\n/* ---------- промпты"),
    ]
    code = "\n".join(parts).replace("today=day0(new Date())", "today=day0(new Date(2026,11,14))")
    return (
        code
        + """
const plans=JSON.parse(require('fs').readFileSync(0,'utf8'));
console.log(JSON.stringify(plans.map(p=>{const s=schedule(p);
  return {days:s.days.map(d=>[key(d.d),d.items.map(x=>[x.t.id,x.k])]),left:s.left,end:key(s.end),
          today:s.doneToday.map(x=>x.t.id)}})));"""
    )


@pytest.mark.skipif(not shutil.which("node") or not FRONT.exists(), reason="нужен Node.js и прототип")
def test_matches_prototype_on_random_plans():
    rnd = random.Random(20261214)
    plans = [random_plan(rnd) for _ in range(400)]
    js = json.loads(
        subprocess.run(
            ["node", "-e", js_harness()], input=json.dumps(plans), capture_output=True, text=True, check=True
        ).stdout
    )
    for i, (p, want) in enumerate(zip(plans, js, strict=True)):
        stages = [Stage([to_py(x) for x in s["tasks"]]) for s in p["stages"]]
        sc = schedule(stages, p["ctx"]["hours"], p["off"], MON)
        got = {
            "days": [[d, [list(x) for x in items]] for d, items in plan_ids(sc)],
            "left": sc.left,
            "end": sc.end.isoformat(),
            "today": [x.task.id for x in sc.done_today],
        }
        assert got == want, f"план #{i} расходится с прототипом"


def test_harness_uses_real_prototype_code():
    assert re.search(r"function schedule\(p\)", FRONT.read_text(encoding="utf-8"))
