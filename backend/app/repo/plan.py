"""План цели в PostgreSQL: этапы, задачи, шаги, выполнения, план на день."""

import json
from datetime import date
from uuid import UUID

from sqlalchemy import Connection, text

from app.ai.schemas import DecomposerOut, PlannerOut

XP = {"easy": 10, "mid": 20, "hard": 40}
TRAINS_BONUS = 15

TASK_COLS = """t.id, t.stage_id, t.parent_id, t.position, t.title, t.minutes, t.impact, t.impact_why,
    t.difficulty::text AS difficulty, t.my_difficulty::text AS my_difficulty, t.priority, t.why,
    t.done_criteria, t.personal, coalesce(t.trains, '') AS trains, coalesce(t.uses, '') AS uses,
    t.repeat_total AS repeat, t.repeat_gap AS gap, t.atomic, coalesce(t.tip, '') AS tip, t.if_then, t.icon,
    t.say, t.branches, t.step_format, t.step_format_why, t.mind_map,
    coalesce(c.n, 0) AS done_count, c.last_on AS done_on"""

DONE_JOIN = """LEFT JOIN (SELECT task_id, count(*) AS n, max(done_on) AS last_on FROM task_completions
    GROUP BY task_id) c ON c.task_id = t.id"""


def has_plan(c: Connection, goal_id: UUID) -> bool:
    return c.execute(text("SELECT EXISTS (SELECT 1 FROM stages WHERE goal_id = :g)"), {"g": goal_id}).scalar()


def save_plan(c: Connection, goal_id: UUID, out: PlannerOut) -> None:
    c.execute(text("UPDATE goals SET plan_summary = :s WHERE id = :g"), {"s": out.summary, "g": goal_id})
    for si, st in enumerate(out.stages, start=1):
        sid = c.execute(
            text("INSERT INTO stages (goal_id, position, title, result) VALUES (:g, :p, :t, :r) RETURNING id"),
            {"g": goal_id, "p": si, "t": st.title, "r": st.goal},
        ).scalar()
        for ti, t in enumerate(st.tasks, start=1):
            c.execute(
                text(
                    "INSERT INTO tasks (stage_id, position, title, minutes, impact, impact_why, difficulty, priority, "
                    "why, done_criteria, personal, trains, uses, repeat_total, repeat_gap) VALUES (:s, :p, :title, "
                    ":minutes, :impact, :impactWhy, CAST(:difficulty AS difficulty), :priority, :why, :done, "
                    ":personal, :trains, :uses, :repeat, :gap)"
                ),
                # повтор «1 раз» — это обычная задача, как в прототипе
                {"s": sid, "p": ti, **t.model_dump(), "repeat": 0 if t.repeat == 1 else t.repeat},
            )


def load_plan(c: Connection, goal_id: UUID) -> list[dict]:
    stages = [
        dict(r)
        for r in c.execute(
            text("SELECT id, position, title, result FROM stages WHERE goal_id = :g ORDER BY position"), {"g": goal_id}
        ).mappings()
    ]
    rows = c.execute(
        text(
            f"SELECT {TASK_COLS} FROM tasks t JOIN stages s ON s.id = t.stage_id {DONE_JOIN} "
            "WHERE s.goal_id = :g ORDER BY t.position"
        ),
        {"g": goal_id},
    ).mappings()
    by_stage: dict[UUID, list[dict]] = {s["id"]: [] for s in stages}
    subs: dict[UUID, list[dict]] = {}
    for r in rows:
        t = _task(dict(r))
        if t["parent_id"]:
            subs.setdefault(t["parent_id"], []).append(t)
        else:
            by_stage[t["stage_id"]].append(t)
    for s in stages:
        s["tasks"] = by_stage[s["id"]]
        for t in s["tasks"]:
            t["sub"] = subs.get(t["id"], [])
            if t["sub"]:
                t["is_done"] = all(u["is_done"] for u in t["sub"])
    return stages


def _task(r: dict) -> dict:
    r["is_done"] = r["done_count"] >= r["repeat"] if r["repeat"] else r["done_count"] > 0
    r["effective_difficulty"] = r["my_difficulty"] or r["difficulty"]
    return r


def owned_task(c: Connection, user_id: UUID, task_id: UUID) -> dict | None:
    row = (
        c.execute(
            text(
                f"SELECT {TASK_COLS}, s.goal_id, g.title AS goal_title, g.level, g.hard_text, g.weeks, "
                "g.hours_per_day::float AS hours_per_day, "
                "(SELECT count(*) FROM tasks x WHERE x.parent_id = t.id) AS sub_count, "
                "(SELECT coalesce(p.trains, '') FROM tasks p WHERE p.id = t.parent_id) AS parent_trains "
                f"FROM tasks t JOIN stages s ON s.id = t.stage_id JOIN goals g ON g.id = s.goal_id {DONE_JOIN} "
                "WHERE t.id = :t AND g.user_id = :u"
            ),
            {"t": task_id, "u": user_id},
        )
        .mappings()
        .first()
    )
    return _task(dict(row)) if row else None


def save_split(c: Connection, task: dict, out: DecomposerOut) -> None:
    if out.atomic or len(out.steps) < 2:
        c.execute(text("UPDATE tasks SET atomic = true, tip = :tip WHERE id = :t"), {"tip": out.tip, "t": task["id"]})
        return
    ids = []
    for i, st in enumerate(out.steps, start=1):
        ids.append(
            c.execute(
                text(
                    "INSERT INTO tasks (stage_id, parent_id, position, title, minutes, impact, difficulty, priority, "
                    "done_criteria, if_then, icon, say) VALUES (:s, :parent, :p, :title, :minutes, :impact, "
                    "CAST(:difficulty AS difficulty), :priority, :done, :if_then, :icon, :say) RETURNING id"
                ),
                {
                    "s": task["stage_id"],
                    "parent": task["id"],
                    "p": i,
                    "impact": task["impact"],
                    "priority": task["priority"],
                    **st.model_dump(exclude={"branches"}),
                },
            ).scalar()
        )
    for st, sid in zip(out.steps, ids, strict=True):
        if st.branches:
            br = [{"label": b.label, "to": str(ids[b.go - 1])} for b in st.branches]
            c.execute(
                text("UPDATE tasks SET branches = CAST(:b AS jsonb) WHERE id = :t"), {"b": json.dumps(br), "t": sid}
            )
    c.execute(
        text("UPDATE tasks SET step_format = :f, step_format_why = :w, mind_map = CAST(:m AS jsonb) WHERE id = :t"),
        {
            "f": out.format,
            "w": out.format_why,
            "t": task["id"],
            "m": json.dumps(out.map.model_dump(), ensure_ascii=False) if out.map else None,
        },
    )
    # если задачу уже отметили сделанной целиком, её шаги тоже считаются сделанными
    if task["done_count"]:
        c.execute(
            text(
                "INSERT INTO task_completions (task_id, instance_no, done_on, was_planned, xp) "
                "SELECT id, 0, :d, false, 0 FROM tasks WHERE parent_id = :t"
            ),
            {"d": task["done_on"], "t": task["id"]},
        )


def xp_for(task: dict) -> int:
    trains = task["trains"] or task.get("parent_trains") or ""
    return XP[task["effective_difficulty"]] + (TRAINS_BONUS if trains else 0)


def complete(c: Connection, task: dict, goal_id: UUID, done_on: date) -> dict:
    k = task["done_count"]
    planned = c.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM planned_items WHERE goal_id = :g AND day = :d AND task_id = :t "
            "AND instance_no = :k)"
        ),
        {"g": goal_id, "d": done_on, "t": task["id"], "k": k},
    ).scalar()
    xp = xp_for(task)
    c.execute(
        text(
            "INSERT INTO task_completions (task_id, instance_no, done_on, was_planned, xp) VALUES (:t, :k, :d, :p, :xp)"
        ),
        {"t": task["id"], "k": k, "d": done_on, "p": planned, "xp": xp},
    )
    return {"instance_no": k, "xp": xp, "was_planned": planned}


def undo(c: Connection, task_id: UUID) -> int:
    """Снять последнюю отметку. Возвращает, сколько опыта она давала."""
    row = c.execute(
        text(
            "DELETE FROM task_completions WHERE id = (SELECT id FROM task_completions WHERE task_id = :t "
            "ORDER BY instance_no DESC LIMIT 1) RETURNING xp"
        ),
        {"t": task_id},
    ).first()
    return row.xp if row else 0


def set_my_difficulty(c: Connection, task_id: UUID, value: str | None) -> None:
    c.execute(text("UPDATE tasks SET my_difficulty = CAST(:v AS difficulty) WHERE id = :t"), {"v": value, "t": task_id})


def record_planned(c: Connection, goal_id: UUID, day: date, items: list[tuple[UUID, int]]) -> None:
    for task_id, k in items:
        c.execute(
            text(
                "INSERT INTO planned_items (goal_id, day, task_id, instance_no) VALUES (:g, :d, :t, :k) "
                "ON CONFLICT DO NOTHING"
            ),
            {"g": goal_id, "d": day, "t": task_id, "k": k},
        )
