"""Чтение профиля человека для промптов."""

from uuid import UUID

from sqlalchemy import Connection, text

from app.ai.context import PROFILE_FIELDS, Profile


def load_profile(c: Connection, user_id: UUID) -> Profile | None:
    """Профиль, пункты по 8 видам и прогресс по слабым сторонам. None — если ничего не заполнено."""
    p = Profile()
    row = c.execute(text("SELECT summary, about_text FROM profiles WHERE user_id = :u"), {"u": user_id}).first()
    if row:
        p.summary, p.about = row.summary, row.about_text
    kinds = {k for k, _ in PROFILE_FIELDS}
    for r in c.execute(
        text("SELECT kind::text AS kind, text FROM profile_items WHERE user_id = :u ORDER BY id"), {"u": user_id}
    ):
        if r.kind in kinds:
            getattr(p, r.kind).append(r.text)
    # выполненные задачи, которые тренировали слабую сторону: основа уровней роста
    for r in c.execute(
        text(
            "SELECT lower(t.trains) AS trains, count(*) AS n FROM task_completions tc "
            "JOIN tasks t ON t.id = tc.task_id JOIN stages s ON s.id = t.stage_id JOIN goals g ON g.id = s.goal_id "
            "WHERE g.user_id = :u AND coalesce(t.trains, '') <> '' GROUP BY lower(t.trains)"
        ),
        {"u": user_id},
    ):
        p.growth[r.trains] = r.n
    filled = p.summary or p.about.strip() or any(getattr(p, k) for k in kinds)
    return p if filled else None
