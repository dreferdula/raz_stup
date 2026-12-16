#!/bin/sh
# Восстановление базы из копии (задача #25, runbook — docs/runbook.md).
#   restore.sh latest                          — самая свежая копия
#   restore.sh stupeni-20261216-030000.dump    — конкретная копия из BACKUP_DIR
#
# Перед восстановлением остановите сервер: docker compose stop app.
# Восстановление идёт одной транзакцией: если что-то пойдёт не так, база останется как была.
set -eu

DIR=${BACKUP_DIR:-/backups}
arg=${1:?"укажите файл копии или latest"}

if [ "$arg" = latest ]; then
    file=$(ls -1t "$DIR"/stupeni-*.dump 2> /dev/null | head -n 1)
    [ -n "$file" ] || { echo "в $DIR нет ни одной копии" >&2; exit 1; }
elif [ -f "$arg" ]; then
    file=$arg
else
    file="$DIR/$arg"
fi
[ -f "$file" ] || { echo "нет файла $file" >&2; exit 1; }

pg_restore --list "$file" > /dev/null
pg_restore --clean --if-exists --no-owner --single-transaction --dbname "$PGDATABASE" "$file"
echo "restored: $(basename "$file")"
