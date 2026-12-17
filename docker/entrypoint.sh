#!/bin/sh
# Старт контейнера: накатить миграции и запустить сервер.
# RUN_MIGRATIONS=0 — пропустить миграции (если их запускает отдельный шаг деплоя).
set -e

if [ "${RUN_MIGRATIONS:-1}" = "1" ]; then
    alembic upgrade head
fi

exec python -m uvicorn app.main:app \
    --host 0.0.0.0 \
    --port "${PORT:-8000}" \
    --proxy-headers \
    --no-access-log \
    --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}" \
    "$@"
