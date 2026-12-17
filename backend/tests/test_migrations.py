"""Задача #2: миграция создаёт схему, ограничения работают, откат чистый.

Нужен PostgreSQL: TEST_DATABASE_URL=postgresql+psycopg://user:pass@host:port/db
База должна быть пустой — тест сам накатывает и откатывает схему.
"""

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.main import create_app
from tests.conftest import ALEMBIC_INI

pytestmark = pytest.mark.db


EXPECTED_TABLES = {
    "users",
    "login_tokens",
    "profiles",
    "profile_items",
    "interview_answers",
    "goals",
    "strategies",
    "stages",
    "tasks",
    "planned_items",
    "task_completions",
    "chat_messages",
    "game_state",
    "achievements",
    "alerts",
    "ai_requests",
    "subscriptions",
    "sessions",
    "feedback",
}


def tables(engine) -> set[str]:
    with engine.connect() as c:
        rows = c.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public'"))
        return {r[0] for r in rows} - {"alembic_version"}


def test_upgrade_creates_all_tables_and_view(migrated):
    assert tables(migrated) == EXPECTED_TABLES
    with migrated.connect() as c:
        assert c.execute(text("SELECT count(*) FROM pg_views WHERE viewname='slips'")).scalar() == 1


def test_ready_ok_with_database(migrated, pg_url, settings_env):
    settings_env(DATABASE_URL=pg_url)
    r = TestClient(create_app()).get("/ready")
    assert r.status_code == 200
    assert r.json()["db"] == "ok"


def _goal(c) -> str:
    uid = c.execute(text("INSERT INTO users(email) VALUES ('t@example.com') RETURNING id")).scalar()
    return c.execute(
        text(
            "INSERT INTO goals(user_id, title, weeks, hours_per_day, level) "
            "VALUES (:u, 'Выучить английский до B2', 12, 1.5, 'новичок') RETURNING id"
        ),
        {"u": uid},
    ).scalar()


@pytest.mark.parametrize(
    "bad_sql",
    [
        "INSERT INTO users(display_name) VALUES ('без входа')",
        "UPDATE goals SET days_off = '{0,1,2,3,4,5,6}'",
        "UPDATE goals SET title = 'коротко'",
    ],
)
def test_constraints_reject_bad_data(migrated, bad_sql):
    with migrated.begin() as c:
        _goal(c)
    with pytest.raises(IntegrityError), migrated.begin() as c:
        c.execute(text(bad_sql))


def test_task_minutes_limit(migrated):
    with migrated.begin() as c:
        gid = _goal(c)
        sid = c.execute(
            text("INSERT INTO stages(goal_id, position, title) VALUES (:g, 1, 'Этап') RETURNING id"),
            {"g": gid},
        ).scalar()
    with pytest.raises(IntegrityError), migrated.begin() as c:
        c.execute(
            text("INSERT INTO tasks(stage_id, position, title, minutes, impact) VALUES (:s, 1, 'Задача', 600, 5)"),
            {"s": sid},
        )


def test_deleting_user_removes_everything(migrated):
    with migrated.begin() as c:
        gid = _goal(c)
        sid = c.execute(
            text("INSERT INTO stages(goal_id, position, title) VALUES (:g, 1, 'Этап') RETURNING id"),
            {"g": gid},
        ).scalar()
        c.execute(
            text("INSERT INTO tasks(stage_id, position, title, minutes, impact) VALUES (:s, 1, 'Задача', 30, 5)"),
            {"s": sid},
        )
        c.execute(text("DELETE FROM users"))
        for t in ("goals", "stages", "tasks"):
            assert c.execute(text(f"SELECT count(*) FROM {t}")).scalar() == 0


def test_deleting_user_removes_data_in_every_table(migrated):
    """GDPR: удаление пользователя стирает его данные во всех таблицах, журнал ИИ обезличивается."""
    with migrated.begin() as c:

        def q(sql, **params):
            res = c.execute(text(sql), params)
            return res.scalar() if res.returns_rows else None

        uid = q("INSERT INTO users(email) VALUES ('gdpr@example.com') RETURNING id")
        q("INSERT INTO login_tokens(token_hash, user_id, expires_at) VALUES ('t1', :u, now())", u=uid)
        q("INSERT INTO sessions(token_hash, user_id, expires_at) VALUES ('s1', :u, now())", u=uid)
        q("INSERT INTO profiles(user_id, summary) VALUES (:u, 'кратко')", u=uid)
        q("INSERT INTO profile_items(user_id, kind, text) VALUES (:u, 'strengths', 'упорство')", u=uid)
        q("INSERT INTO interview_answers(user_id, question_no, answer) VALUES (:u, 1, 'ответ')", u=uid)
        gid = q(
            "INSERT INTO goals(user_id, title, weeks, hours_per_day, level) "
            "VALUES (:u, 'Выучить испанский', 8, 1, 'нуль') RETURNING id",
            u=uid,
        )
        q(
            "INSERT INTO strategies(goal_id, position, name, weeks, load, score) VALUES (:g, 1, 'С1', 8, 2, 7)",
            g=gid,
        )
        sid = q("INSERT INTO stages(goal_id, position, title) VALUES (:g, 1, 'Этап') RETURNING id", g=gid)
        tid = q(
            "INSERT INTO tasks(stage_id, position, title, minutes, impact) "
            "VALUES (:s, 1, 'Задача', 30, 5) RETURNING id",
            s=sid,
        )
        q("INSERT INTO planned_items(goal_id, day, task_id) VALUES (:g, current_date, :t)", g=gid, t=tid)
        q("INSERT INTO task_completions(task_id, done_on, xp) VALUES (:t, current_date, 10)", t=tid)
        q("INSERT INTO chat_messages(goal_id, role, text) VALUES (:g, 'user', 'привет')", g=gid)
        q("INSERT INTO game_state(user_id, xp) VALUES (:u, 10)", u=uid)
        q("INSERT INTO feedback(user_id, kind, text) VALUES (:u, 'idea', 'добавьте тёмную тему')", u=uid)
        q("INSERT INTO achievements(user_id, code) VALUES (:u, 'first')", u=uid)
        q("INSERT INTO alerts(user_id, code) VALUES (:u, 'stuck-x-2')", u=uid)
        q("INSERT INTO ai_requests(user_id, agent, model, parsed_ok) VALUES (:u, 'strategist', 'm', true)", u=uid)
        q(
            "INSERT INTO subscriptions(user_id, provider, provider_ref, status, current_period_end) "
            "VALUES (:u, 'p', 'ref1', 'active', now())",
            u=uid,
        )

        q("DELETE FROM users WHERE id = :u", u=uid)

        for t in sorted(EXPECTED_TABLES - {"ai_requests"}):
            assert q(f"SELECT count(*) FROM {t}") == 0, f"после удаления пользователя остались строки в {t}"
        # журнал запросов к ИИ нужен для статистики расходов, но без привязки к человеку
        assert q("SELECT count(*) FROM ai_requests WHERE user_id IS NULL") == 1


def test_downgrade_then_upgrade_again(pg_url, settings_env):
    settings_env(DATABASE_URL=pg_url)
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_INI.parent / "migrations"))
    engine = create_engine(pg_url)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    assert tables(engine) == set()
    command.upgrade(cfg, "head")
    assert tables(engine) == EXPECTED_TABLES
    command.downgrade(cfg, "base")
    engine.dispose()


def test_schema_sql_matches_migrations(pg_url, settings_env):
    """db/schema.sql (приложение Б отчёта) должен описывать ровно то, что дают все миграции."""
    settings_env(DATABASE_URL=pg_url)
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_INI.parent / "migrations"))
    engine = create_engine(pg_url)
    q = text(
        "SELECT table_name, column_name, data_type, is_nullable, coalesce(column_default, '') "
        "FROM information_schema.columns WHERE table_schema = 'public' AND table_name <> 'alembic_version' "
        "ORDER BY 1, 2"
    )
    command.upgrade(cfg, "head")
    with engine.connect() as c:
        by_migrations = c.execute(q).all()
    command.downgrade(cfg, "base")
    schema = (ALEMBIC_INI.parents[1] / "db" / "schema.sql").read_text(encoding="utf-8")
    try:
        with engine.begin() as c:
            c.exec_driver_sql(schema)
        with engine.connect() as c:
            by_schema = c.execute(q).all()
    finally:
        with engine.begin() as c:
            c.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
        engine.dispose()
    assert by_schema == by_migrations
