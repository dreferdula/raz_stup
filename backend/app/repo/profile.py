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


# --- профиль: чтение и правка ----------------------------------------------------------------


def get_profile(c: Connection, user_id: UUID) -> dict:
    row = (
        c.execute(text("SELECT summary, about_text, updated_at FROM profiles WHERE user_id = :u"), {"u": user_id})
        .mappings()
        .first()
    )
    items = [
        dict(r)
        for r in c.execute(
            text(
                "SELECT id, kind::text AS kind, text, source::text AS source FROM profile_items "
                "WHERE user_id = :u ORDER BY id"
            ),
            {"u": user_id},
        ).mappings()
    ]
    return {
        "summary": row["summary"] if row else "",
        "about": row["about_text"] if row else "",
        "updated_at": row["updated_at"] if row else None,
        "items": items,
    }


def set_about(c: Connection, user_id: UUID, about: str) -> None:
    c.execute(
        text(
            "INSERT INTO profiles (user_id, about_text) VALUES (:u, :a) "
            "ON CONFLICT (user_id) DO UPDATE SET about_text = :a, updated_at = now()"
        ),
        {"u": user_id, "a": about},
    )


def set_summary(c: Connection, user_id: UUID, summary: str) -> None:
    c.execute(
        text(
            "INSERT INTO profiles (user_id, summary) VALUES (:u, :s) "
            "ON CONFLICT (user_id) DO UPDATE SET summary = :s, updated_at = now()"
        ),
        {"u": user_id, "s": summary},
    )


def clear_answers(c: Connection, user_id: UUID) -> None:
    c.execute(text("DELETE FROM interview_answers WHERE user_id = :u"), {"u": user_id})


def add_item(c: Connection, user_id: UUID, kind: str, item: str, source: str = "manual") -> int | None:
    return c.execute(
        text(
            "INSERT INTO profile_items (user_id, kind, text, source) "
            "VALUES (:u, CAST(:k AS profile_kind), :t, CAST(:s AS item_source)) ON CONFLICT DO NOTHING RETURNING id"
        ),
        {"u": user_id, "k": kind, "t": item, "s": source},
    ).scalar()


def delete_item(c: Connection, user_id: UUID, item_id: int) -> bool:
    return (
        c.execute(
            text("DELETE FROM profile_items WHERE id = :i AND user_id = :u"), {"i": item_id, "u": user_id}
        ).rowcount
        > 0
    )


def replace_from_interview(c: Connection, user_id: UUID, summary: str, lists: dict[str, list[str]]) -> None:
    """Профайлер пересобрал профиль: заменяем его пункты, а добавленные вручную и найденные детектором оставляем."""
    c.execute(
        text(
            "INSERT INTO profiles (user_id, summary) VALUES (:u, :s) "
            "ON CONFLICT (user_id) DO UPDATE SET summary = :s, updated_at = now()"
        ),
        {"u": user_id, "s": summary},
    )
    c.execute(text("DELETE FROM profile_items WHERE user_id = :u AND source = 'interview'"), {"u": user_id})
    for kind, items in lists.items():
        for it in items:
            add_item(c, user_id, kind, it, "interview")


def clear_profile(c: Connection, user_id: UUID) -> None:
    for t in ("profile_items", "interview_answers", "profiles"):
        c.execute(text(f"DELETE FROM {t} WHERE user_id = :u"), {"u": user_id})


# --- интервью --------------------------------------------------------------------------------


def answers(c: Connection, user_id: UUID) -> list[dict]:
    return [
        dict(r)
        for r in c.execute(
            text(
                "SELECT question_no, answer, followup_q, followup_a, clarity FROM interview_answers "
                "WHERE user_id = :u ORDER BY question_no"
            ),
            {"u": user_id},
        ).mappings()
    ]


def save_answer(c: Connection, user_id: UUID, no: int, answer: str, clarity: int, followup_q: str | None) -> None:
    c.execute(
        text(
            "INSERT INTO interview_answers (user_id, question_no, answer, clarity, followup_q, followup_a) "
            "VALUES (:u, :n, :a, :cl, :fq, NULL) ON CONFLICT (user_id, question_no) DO UPDATE SET answer = :a, "
            "clarity = :cl, followup_q = :fq, followup_a = NULL, updated_at = now()"
        ),
        {"u": user_id, "n": no, "a": answer, "cl": clarity, "fq": followup_q},
    )


def save_followup(c: Connection, user_id: UUID, no: int, followup_a: str) -> bool:
    return (
        c.execute(
            text(
                "UPDATE interview_answers SET followup_a = :fa, updated_at = now() "
                "WHERE user_id = :u AND question_no = :n AND coalesce(followup_q, '') <> ''"
            ),
            {"u": user_id, "n": no, "fa": followup_a},
        ).rowcount
        > 0
    )
