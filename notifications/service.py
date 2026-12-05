from datetime import timedelta

from django.utils import timezone

from .channels import dispatch
from .models import Notification, NotificationPreference


def get_preferences(user):
    return NotificationPreference.objects.get_or_create(user=user)[0]


def notify(user, kind, title, body="", data=None, severity="info", dedupe_key="", cooldown_hours=0, now=None):
    """Create a notification unless the user muted this kind or the same alert was raised recently."""
    if user is None:
        return None
    preferences = get_preferences(user)
    if kind in preferences.muted_kinds:
        return None
    if dedupe_key and cooldown_hours:
        since = (now or timezone.now()) - timedelta(hours=cooldown_hours)
        if Notification.objects.filter(user=user, dedupe_key=dedupe_key, created_at__gte=since).exists():
            return None
    notification = Notification.objects.create(
        user=user, kind=kind, severity=severity, title=title[:160], body=body,
        data=data or {}, dedupe_key=dedupe_key)
    dispatch(notification, preferences)
    return notification