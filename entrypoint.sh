#!/bin/sh
set -e

DB_PATH="${BOX_DB_PATH:-/app/db.sqlite3}"
mkdir -p "$(dirname "$DB_PATH")" /app/media /app/backups

if [ ! -f "$DB_PATH" ]; then
    cp /app/db.seed.sqlite3 "$DB_PATH"
fi

python manage.py migrate --noinput
exec waitress-serve --listen=0.0.0.0:8008 boxmanager.wsgi:application
