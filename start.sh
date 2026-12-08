#!/bin/sh
# Render / single-container start. Runs migrations, static files and instrument seeding, then
# starts Celery (worker + beat) in the background and gunicorn in the foreground.
set -e
echo "SETTINGS=${DJANGO_SETTINGS_MODULE:-config.settings}"

python manage.py migrate --noinput
python manage.py collectstatic --noinput
python manage.py seed_instruments

python manage.py shell -c "
from django.conf import settings
from django.core.cache import cache
from market_data.models import Instrument
print('[CACHE] backend', settings.CACHES['default']['BACKEND'], flush=True)
try:
    cache.set('t', 1, 60); print('[CACHE] roundtrip', cache.get('t'), flush=True)
except Exception as exc:
    print('[CACHE] FAILED:', exc, flush=True)
print('[SCAN] instruments', Instrument.objects.count(), flush=True)
"

celery -A config worker -B --schedule=/tmp/celerybeat-schedule --loglevel=info --concurrency=1 --pool=solo &
exec gunicorn config.wsgi:application --bind 0.0.0.0:${PORT:-10000} \
  --worker-class gthread --workers 2 --threads 4 --timeout 120 --access-logfile -