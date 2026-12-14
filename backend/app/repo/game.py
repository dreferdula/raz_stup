"""Данные игровой системы: события выполнения, что было в плане, полученные достижения и показанные окна."""

from datetime import date
from uuid import UUID

from sqlalchemy import Connection, text

from app.services.game import Event, GoalView, Popup, StageView, TaskView


def events(c: Connection, user_id: UUID) -> list[Event]:
    rows = c.execute(
        text(
            "SELECT tc.task_id::text AS task_id, tc.instance_no AS k, tc.done_on AS day, tc.was_planned, "
            "coalesce(t.my_difficulty, t.difficulty)::text AS difficulty, "
            "coalesce(nullif(t.trains, ''), p.trains, '') AS trains, coalesce(nullif(t.uses, ''), p.uses, '') AS uses "
            "FROM task_completions tc JOIN tasks t ON t.id = tc.task_id LEFT JOIN tasks p ON p.id = t.parent_id "
            "JOIN stages s ON s.id = t.stage_id JOIN goals g ON g.id = s.goal_id WHERE g.user_id = :u ORDER BY tc.id"
        ),
        {"u": user_id},
    ).mappings()
    return [
        Event(r["task_id"], r["k"], r["day"], r["difficulty"], r["trains"], r["uses"], r["was_planned"]) for r in rows
    ]


def goal_view(c: Connection, goal: dict, stages: list[dict]) -> GoalView:
    """stages — результат repo.plan.load_plan (с шагами и признаком выполнения)."""
    all_tasks: dict[str, TaskView] = {}
    out = []
    for s in stages:
        top = []
        for t in s["tasks"]:
            tv = TaskView(str(t["id"]), t["title"], t["is_done"], t["effective_difficulty"], False, t["repeat"])
            top.append(tv)
            all_tasks[tv.id] = tv
            for u in t["sub"]:
                all_tasks[str(u["id"])] = TaskView(
                    str(u["id"]), u["title"], u["is_done"], u["effective_difficulty"], True
                )
        out.append(StageView(str(s["id"]), s["title"], top))
    return GoalView(str(goal["id"]), goal["title"], out, all_tasks)


def planned(c: Connection, goal_id: UUID) -> dict[date, list[tuple[str, int]]]:
    out: dict[date, list[tuple[str, int]]] = {}
    for r in c.execute(
        text("SELECT day, task_id::text AS task_id, instance_no FROM planned_items WHERE goal_id = :g"), {"g": goal_id}
    ):
        out.setdefault(r.day, []).append((r.task_id, r.instance_no))
    return out


def earned(c: Connection, user_id: UUID) -> dict[str, dict]:
    return {
        r["code"]: dict(r)
        for r in c.execute(
            text("SELECT code, xp, earned_on FROM achievements WHERE user_id = :u ORDER BY earned_on, code"),
            {"u": user_id},
        ).mappings()
    }


def seen(c: Connection, user_id: UUID) -> set[str]:
    return {r.code for r in c.execute(text("SELECT code FROM alerts WHERE user_id = :u"), {"u": user_id})}


def first_unfinished(c: Connection, user_id: UUID) -> str:
    return (
        c.execute(
            text("SELECT text FROM profile_items WHERE user_id = :u AND kind = 'unfinished' ORDER BY id LIMIT 1"),
            {"u": user_id},
        ).scalar()
        or ""
    )


def total_xp(c: Connection, user_id: UUID) -> int:
    return c.execute(
        text(
            "SELECT coalesce((SELECT sum(tc.xp) FROM task_completions tc JOIN tasks t ON t.id = tc.task_id "
            "JOIN stages s ON s.id = t.stage_id JOIN goals g ON g.id = s.goal_id WHERE g.user_id = :u), 0) "
            "+ coalesce((SELECT sum(xp) FROM achievements WHERE user_id = :u), 0)"
        ),
        {"u": user_id},
    ).scalar()


def save(c: Connection, user_id: UUID, popups: list[Popup], today: date) -> None:
    for p in popups:
        if p.kind == "ach" and not p.actions:
            c.execute(
                text(
                    "INSERT INTO achievements (user_id, code, xp, earned_on) VALUES (:u, :c, :x, :d) "
                    "ON CONFLICT DO NOTHING"
                ),
                {"u": user_id, "c": p.code, "x": p.xp, "d": today},
            )
        else:
            c.execute(
                text("INSERT INTO alerts (user_id, code, shown_on) VALUES (:u, :c, :d) ON CONFLICT DO NOTHING"),
                {"u": user_id, "c": p.code, "d": today},
            )
    c.execute(
        text(
            "INSERT INTO game_state (user_id, xp) VALUES (:u, :x) "
            "ON CONFLICT (user_id) DO UPDATE SET xp = :x, updated_at = now()"
        ),
        {"u": user_id, "x": total_xp(c, user_id)},
    )
