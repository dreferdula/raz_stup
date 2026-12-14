"""Начальная схема: 17 таблиц и представление slips.

SQL первой версии схемы заморожен в migrations/sql/0001_initial.sql: миграция не должна меняться
после того, как её применили. Актуальная полная схема для чтения — db/schema.sql, её совпадение
с результатом всех миграций проверяет тест test_schema_sql_matches_migrations.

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

SCHEMA = Path(__file__).resolve().parents[1] / "sql" / "0001_initial.sql"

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
