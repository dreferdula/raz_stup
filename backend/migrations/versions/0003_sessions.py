"""Вход по ссылке на почту: сессии и время выдачи токенов.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-14
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        ALTER TABLE login_tokens ADD COLUMN created_at timestamptz NOT NULL DEFAULT now();
        CREATE INDEX login_tokens_user_idx ON login_tokens (user_id, created_at);

        CREATE TABLE sessions (
            token_hash  text PRIMARY KEY,
            user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at  timestamptz NOT NULL DEFAULT now(),
            expires_at  timestamptz NOT NULL,
            last_seen   timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX sessions_user_idx ON sessions (user_id);
        """
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql(
        "DROP TABLE sessions; DROP INDEX login_tokens_user_idx; ALTER TABLE login_tokens DROP COLUMN created_at"
    )
