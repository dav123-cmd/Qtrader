from django.contrib.sessions.models import Session
from django.utils import timezone

from .models import UserSession


def active_sessions(user):
    rows = list(UserSession.objects.filter(user=user))
    keys = [r.session_key for r in rows]
    live = set(
        Session.objects.filter(session_key__in=keys, expire_date__gt=timezone.now())
        .values_list("session_key", flat=True)
    )
    stale = [r.pk for r in rows if r.session_key not in live]
    if stale:
        UserSession.objects.filter(pk__in=stale).delete()
    return [r for r in rows if r.session_key in live]


def revoke(row):
    Session.objects.filter(session_key=row.session_key).delete()
    row.delete()


def revoke_others(user, current_key):
    count = 0
    for row in active_sessions(user):
        if row.session_key != current_key:
            revoke(row)
            count += 1
    return count