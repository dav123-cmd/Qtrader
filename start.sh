#!/bin/sh
echo "SETTINGS=$DJANGO_SETTINGS_MODULE"
python manage.py migrate --noinput
python manage.py createsuperuser --noinput || true
python manage.py showmigrations accounts
exec gunicorn config.wsgi:application --bind 0.0.0.0:${PORT:-10000}