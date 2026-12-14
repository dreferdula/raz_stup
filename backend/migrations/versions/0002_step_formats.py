"""Форматы шагов и видеогайд: план «когда — то», пиктограмма, озвучка, развилки, карта темы.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-14
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        """
        ALTER TABLE tasks
            ADD COLUMN if_then         text  NOT NULL DEFAULT '',
            ADD COLUMN icon            text  NOT NULL DEFAULT '',
            ADD COLUMN say             text  NOT NULL DEFAULT '',
            ADD COLUMN branches        jsonb NOT NULL DEFAULT '[]',
            ADD COLUMN step_format     text  CHECK (step_format IN ('checklist', 'flow', 'map')),
            ADD COLUMN step_format_why text  NOT NULL DEFAULT '',
            ADD COLUMN mind_map        jsonb
        """
    )


def downgrade() -> None:
    op.get_bind().exec_driver_sql(
        "ALTER TABLE tasks DROP COLUMN if_then, DROP COLUMN icon, DROP COLUMN say, DROP COLUMN branches, "
        "DROP COLUMN step_format, DROP COLUMN step_format_why, DROP COLUMN mind_map"
    )
