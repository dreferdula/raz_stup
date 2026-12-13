"""Начальная схема: 17 таблиц и представление slips.

Источник схемы — db/schema.sql в корне репозитория (он же приложение Б отчёта),
чтобы схема существовала в одном экземпляре.

Revision ID: 0001
Revises:
Create Date: 2026-12-13
"""

from pathlib import Path

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = Path(__file__).resolve().parents[3] / "db" / "schema.sql"

TABLES = [
    "subscriptions",
    "ai_requests",
    "alerts",
    "achievements",
    "game_state",
    "chat_messages",
    "task_completions",
    "planned_items",
    "tasks",
    "stages",
    "strategies",
    "goals",
    "interview_answers",
    "profile_items",
    "profiles",
    "login_tokens",
    "users",
]
TYPES = ["ai_agent", "chat_role", "item_source", "profile_kind", "tier", "goal_status", "difficulty"]


def upgrade() -> None:
    # exec_driver_sql: SQL уходит в драйвер как есть, приведения вида ::smallint[] не путаются с параметрами
    op.get_bind().exec_driver_sql(SCHEMA.read_text(encoding="utf-8"))


def downgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql("DROP VIEW IF EXISTS slips")
    bind.exec_driver_sql("ALTER TABLE IF EXISTS goals DROP CONSTRAINT IF EXISTS goals_chosen_fk")
    for t in TABLES:
        bind.exec_driver_sql(f"DROP TABLE IF EXISTS {t}")
    for t in TYPES:
        bind.exec_driver_sql(f"DROP TYPE IF EXISTS {t}")
