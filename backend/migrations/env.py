"""Окружение Alembic: берёт адрес базы из настроек приложения."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine

from app.config import get_settings

config = context.config
if config.config_file_name:
    # не отключать логгеры приложения, созданные до миграций (иначе после alembic они молчат)
    fileConfig(config.config_file_name, disable_existing_loggers=False)

url = get_settings().database_url


def run_offline() -> None:
    context.configure(url=url, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_online() -> None:
    engine = create_engine(url)
    with engine.connect() as conn:
        context.configure(connection=conn)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_offline()
else:
    run_online()
