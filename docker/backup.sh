#!/bin/sh
# Снимок базы «Ступеней» (задача #25).
# Подключение — из переменных PGHOST, PGUSER, PGPASSWORD, PGDATABASE.
# BACKUP_DIR — куда класть копии (по умолчанию /backups), BACKUP_KEEP — сколько хранить (по умолчанию 7).
#
# Копия пишется во временный файл и проверяется pg_restore --list: битый файл не займёт место целой копии,
# а старые копии удаляются только после того, как новая записана и проверена.
set -eu

DIR=${BACKUP_DIR:-/backups}
KEEP=${BACKUP_KEEP:-7}
mkdir -p "$DIR"

name="stupeni-$(date -u +%Y%m%d-%H%M%S).dump"
tmp="$DIR/.$name.part"
trap 'rm -f "$tmp"' EXIT

pg_dump --format=custom --no-owner --file "$tmp"
pg_restore --list "$tmp" > /dev/null
mv "$tmp" "$DIR/$name"
echo "backup ok: $name ($(du -h "$DIR/$name" | cut -f1))"

# храним KEEP самых свежих, остальные удаляем
ls -1t "$DIR"/stupeni-*.dump | tail -n +"$((KEEP + 1))" | while read -r old; do
    rm -f "$old"
    echo "removed old backup: $(basename "$old")"
done
