#!/bin/sh
echo "SETTINGS=$DJANGO_SETTINGS_MODULE"
python manage.py showmigrations | grep -v "\[X\]"
python manage.py migrate --noinput
python manage.py shell -c "
#import os
#from django.contrib.auth import get_user_model
#U = get_user_model()
#f = U.USERNAME_FIELD
#val = os.environ['DJANGO_SUPERUSER_USERNAME']
#u, created = U.objects.get_or_create(**{f: val})
#u.set_password(os.environ['DJANGO_SUPERUSER_PASSWORD'])
#u.is_staff = u.is_superuser = u.is_active = True
#if hasattr(u, 'email') and not u.email:
    #u.email = os.environ.get('DJANGO_SUPERUSER_EMAIL', '')
#u.save()
#print('ADMIN', f, val, 'created' if created else 'updated', flush=True)
"
python manage.py shell -c "
from django.conf import settings
from django.core.cache import cache
from market_data.models import Instrument
print('[CACHE] debug', settings.DEBUG, flush=True)
print('[CACHE] backend', settings.CACHES['default']['BACKEND'], flush=True)
cache.set('t', 1, 60); print('[CACHE] roundtrip', cache.get('t'), flush=True)
print('[SCAN] instruments', Instrument.objects.count(), flush=True)
print('[SCAN] providers', settings.MARKET_DATA['PROVIDERS'], flush=True)
"


python manage.py shell -c "
from django.core.cache import cache
from django.conf import settings
print('[CACHE]', settings.CACHES['default']['BACKEND'], flush=True)
cache.set('t', 1, 60); print('[CACHE] roundtrip', cache.get('t'), flush=True)
"

celery -A config worker -B --schedule=/tmp/celerybeat-schedule --loglevel=info --concurrency=1 --pool=solo &
python manage.py collectstatic --noinput
exec gunicorn config.wsgi:application --bind 0.0.0.0:${PORT:-10000}
