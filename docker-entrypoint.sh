#!/bin/sh
set -eu
umask 077
# One local SQLite migration/secret initializer at a time, across all services.
mkdir -p "${FITA_DATA_DIR:-/data}"
(
    flock -x 9
    python manage.py migrate --noinput
) 9>"${FITA_DATA_DIR:-/data}/.bootstrap.lock"
exec "$@"
