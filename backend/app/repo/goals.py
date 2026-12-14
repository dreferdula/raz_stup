"""Цели и стратегии в PostgreSQL. Каждый запрос проверяет владельца: чужая цель = «не найдено»."""

from uuid import UUID

from sqlalchemy import Connection, text

from app.ai.schemas import Strategy

GOAL_COLS = (
    "id, title, weeks, hours_per_day::float AS hours_per_day, level, hard_text, days_off, warning, "
    "plan_summary, chosen_strategy_id, status::text AS status, created_at"
)
STRATEGY_COLS = "id, position, name, idea, stages, weeks, load, score, fit, risk, why, personal"


def create_goal(c: Connection, user_id: UUID, g: dict) -> dict:
    row = (
        c.execute(
            text(
                "INSERT INTO goals (user_id, title, weeks, hours_per_day, level, hard_text, days_off) "
                "VALUES (:u, :title, :weeks, :hours_per_day, :level, :hard_text, :days_off) "
                f"RETURNING {GOAL_COLS}"
            ),
            {"u": user_id, **g},
        )
        .mappings()
        .one()
    )
    return dict(row)


def get_goal(c: Connection, user_id: UUID, goal_id: UUID) -> dict | None:
    row = (
        c.execute(text(f"SELECT {GOAL_COLS} FROM goals WHERE id = :g AND user_id = :u"), {"g": goal_id, "u": user_id})
        .mappings()
        .first()
    )
    return dict(row) if row else None


def list_goals(c: Connection, user_id: UUID) -> list[dict]:
    rows = c.execute(
        text(f"SELECT {GOAL_COLS} FROM goals WHERE user_id = :u AND status <> 'archived' ORDER BY created_at DESC"),
        {"u": user_id},
    ).mappings()
    return [dict(r) for r in rows]


def delete_goal(c: Connection, user_id: UUID, goal_id: UUID) -> bool:
    return (
        c.execute(text("DELETE FROM goals WHERE id = :g AND user_id = :u"), {"g": goal_id, "u": user_id}).rowcount > 0
    )


def strategies(c: Connection, goal_id: UUID) -> list[dict]:
    rows = c.execute(
        text(f"SELECT {STRATEGY_COLS} FROM strategies WHERE goal_id = :g ORDER BY position"), {"g": goal_id}
    ).mappings()
    return [dict(r) for r in rows]


def replace_strategies(c: Connection, goal_id: UUID, warning: str, items: list[Strategy]) -> None:
    c.execute(text("DELETE FROM strategies WHERE goal_id = :g"), {"g": goal_id})
    c.execute(text("UPDATE goals SET warning = :w WHERE id = :g"), {"w": warning, "g": goal_id})
    for i, s in enumerate(items, start=1):
        c.execute(
            text(
                "INSERT INTO strategies (goal_id, position, name, idea, stages, weeks, load, score, fit, risk, "
                "why, personal) VALUES (:g, :pos, :name, :idea, :stages, :weeks, :load, :score, :fit, :risk, "
                ":why, :personal)"
            ),
            {"g": goal_id, "pos": i, **s.model_dump()},
        )


def has_plan(c: Connection, goal_id: UUID) -> bool:
    return c.execute(text("SELECT EXISTS (SELECT 1 FROM stages WHERE goal_id = :g)"), {"g": goal_id}).scalar()


def choose_strategy(c: Connection, goal_id: UUID, strategy_id: UUID, drop_plan: bool) -> None:
    if drop_plan:
        c.execute(text("DELETE FROM stages WHERE goal_id = :g"), {"g": goal_id})
        c.execute(text("DELETE FROM planned_items WHERE goal_id = :g"), {"g": goal_id})
        c.execute(text("UPDATE goals SET plan_summary = '' WHERE id = :g"), {"g": goal_id})
    c.execute(text("UPDATE goals SET chosen_strategy_id = :s WHERE id = :g"), {"s": strategy_id, "g": goal_id})


def user_tier(c: Connection, user_id: UUID) -> str:
    return c.execute(text("SELECT tier::text FROM users WHERE id = :u"), {"u": user_id}).scalar() or "free"


def update_goal(c: Connection, goal_id: UUID, fields: dict) -> None:
    for k in ("hours_per_day", "days_off"):
        if k in fields:
            c.execute(text(f"UPDATE goals SET {k} = :v WHERE id = :g"), {"v": fields[k], "g": goal_id})
