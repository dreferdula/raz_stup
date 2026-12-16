"""Обратная связь из приложения (задача #26).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-16
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        CREATE TABLE feedback (
            id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            kind        text NOT NULL CHECK (kind IN ('bug', 'idea', 'other')),
            text        text NOT NULL CHECK (length(text) BETWEEN 1 AND 2000),
            emailed     boolean NOT NULL DEFAULT false,
            created_at  timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX feedback_user_idx ON feedback (user_id, created_at);
        """
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql("DROP TABLE feedback")
