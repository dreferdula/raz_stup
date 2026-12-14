"""Пользователи, одноразовые ссылки для входа и сессии. В базе лежат только SHA-256 хеши токенов."""

import hashlib
from uuid import UUID

from sqlalchemy import Connection, text


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def user_by_email(c: Connection, email: str, create: bool) -> UUID | None:
    uid = c.execute(text("SELECT id FROM users WHERE email = :e"), {"e": email}).scalar()
    if uid is None and create:
        uid = c.execute(
            text("INSERT INTO users (email) VALUES (:e) ON CONFLICT (email) DO UPDATE SET email = :e RETURNING id"),
            {"e": email},
        ).scalar()
    return uid


def recent_links(c: Connection, user_id: UUID) -> int:
    return c.execute(
        text("SELECT count(*) FROM login_tokens WHERE user_id = :u AND created_at > now() - interval '1 hour'"),
        {"u": user_id},
    ).scalar()


def add_link(c: Connection, user_id: UUID, token: str, minutes: int) -> None:
    c.execute(
        text(
            "INSERT INTO login_tokens (token_hash, user_id, expires_at) "
            "VALUES (:h, :u, now() + make_interval(mins => :m))"
        ),
        {"h": token_hash(token), "u": user_id, "m": minutes},
    )


def use_link(c: Connection, token: str) -> UUID | None:
    """Погасить ссылку. Один UPDATE: даже два одновременных перехода по ссылке не дадут двух входов."""
    return c.execute(
        text(
            "UPDATE login_tokens SET used_at = now() WHERE token_hash = :h AND used_at IS NULL "
            "AND expires_at > now() RETURNING user_id"
        ),
        {"h": token_hash(token)},
    ).scalar()


def add_session(c: Connection, user_id: UUID, token: str, days: int) -> None:
    c.execute(
        text(
            "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (:h, :u, now() + make_interval(days => :d))"
        ),
        {"h": token_hash(token), "u": user_id, "d": days},
    )


def session_user(c: Connection, token: str) -> tuple[UUID, str] | None:
    row = c.execute(
        text(
            "UPDATE sessions s SET last_seen = now() FROM users u WHERE s.token_hash = :h AND s.expires_at > now() "
            "AND u.id = s.user_id RETURNING u.id, u.tier::text"
        ),
        {"h": token_hash(token)},
    ).first()
    return (row[0], row[1]) if row else None


def drop_session(c: Connection, token: str) -> None:
    c.execute(text("DELETE FROM sessions WHERE token_hash = :h"), {"h": token_hash(token)})


def me(c: Connection, user_id: UUID) -> dict:
    return dict(
        c.execute(
            text("SELECT id, email, display_name, tz, tier::text AS tier, created_at FROM users WHERE id = :u"),
            {"u": user_id},
        )
        .mappings()
        .one()
    )


def update_me(c: Connection, user_id: UUID, fields: dict) -> None:
    for k in ("display_name", "tz"):
        if k in fields:
            c.execute(text(f"UPDATE users SET {k} = :v WHERE id = :u"), {"v": fields[k], "u": user_id})
