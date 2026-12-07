#!/bin/sh
echo "SETTINGS=$DJANGO_SETTINGS_MODULE"
python manage.py migrate --noinput
python manage.py shell -c "
import os
from django.contrib.auth import get_user_model
U = get_user_model()
f = U.USERNAME_FIELD
val = os.environ['DJANGO_SUPERUSER_USERNAME']
u, created = U.objects.get_or_create(**{f: val})
u.set_password(os.environ['DJANGO_SUPERUSER_PASSWORD'])
u.is_staff = u.is_superuser = u.is_active = True
if hasattr(u, 'email') and not u.email:
    u.email = os.environ.get('DJANGO_SUPERUSER_EMAIL', '')
u.save()
print('ADMIN', f, val, 'created' if created else 'updated', flush=True)
"
python manage.py showmigrations accounts

python - <<'EOF'
import os, redis
u = os.environ.get("REDIS_URL", "")
print("[REDISTEST] scheme:", u.split("://")[0], flush=True)
for url in (u.replace("rediss://", "redis://", 1), u.replace("redis://", "rediss://", 1)):
    try:
        redis.from_url(url, socket_connect_timeout=4, socket_timeout=4).ping()
        print("[REDISTEST] OK with scheme", url.split("://")[0], flush=True)
    except Exception as e:
        print("[REDISTEST] FAIL with scheme", url.split("://")[0], type(e).__name__, flush=True)
EOF

celery -A config worker -B --schedule=/tmp/celerybeat-schedule --loglevel=info --concurrency=1 --pool=solo &
exec gunicorn config.wsgi:application --bind 0.0.0.0:${PORT:-10000}
