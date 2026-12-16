#!/bin/sh
# Расписание бэкапов для сервиса backup в docker-compose.yml.
# Первая копия — сразу после старта, дальше — каждые BACKUP_INTERVAL_HOURS часов (по умолчанию 24).
# Ошибка одной копии не останавливает расписание: она пишется в лог контейнера.
set -eu

INTERVAL=${BACKUP_INTERVAL_HOURS:-24}

until pg_isready -q; do
    sleep 2
done

while true; do
    backup.sh || echo "backup FAILED $(date -u +%Y-%m-%dT%H:%M:%SZ)" >&2
    sleep "$((INTERVAL * 3600))"
done
