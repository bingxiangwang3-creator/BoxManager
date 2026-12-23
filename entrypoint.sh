#!/bin/sh
set -e

DB_PATH="${BOX_DB_PATH:-/app/db.sqlite3}"
mkdir -p "$(dirname "$DB_PATH")" /app/media /app/backups

# Keep a stable device node so the web service can start even if the printer
# is disconnected. Docker's device cgroup rule permits access when it returns.
mkdir -p /dev/usb
if [ ! -e /dev/usb/lp0 ]; then
    mknod /dev/usb/lp0 c 180 0 2>/dev/null || true
    chmod 600 /dev/usb/lp0 2>/dev/null || true
fi

if [ ! -f "$DB_PATH" ]; then
    cp /app/db.seed.sqlite3 "$DB_PATH"
fi

python manage.py migrate --noinput
exec waitress-serve --listen=0.0.0.0:8008 boxmanager.wsgi:application
