#!/bin/sh
set -e
if [ "${RUN_MIGRATIONS:-false}" = "true" ]; then
  python manage.py migrate --noinput
  python manage.py collectstatic --noinput
  # Without instruments the symbol dropdowns are empty and no chart can load. Safe to re-run.
  python manage.py seed_instruments
fi
exec "$@"