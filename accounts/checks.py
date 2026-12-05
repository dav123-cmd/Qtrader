from django.conf import settings

from . import two_factor


def security_checks(user):
    enabled = two_factor.is_enabled(user)
    left = two_factor.recovery_remaining(user)
    return [
        {"id": "2fa", "label": "Two-factor authentication", "ok": enabled,
         "detail": "Enabled" if enabled else "Not enabled. Set it up below."},
        {"id": "recovery", "label": "Recovery codes", "ok": enabled and left >= 3,
         "detail": f"{left} unused" if enabled else "Available after 2FA is on"},
        {"id": "key", "label": "Encryption key", "ok": bool(settings.FIELD_ENCRYPTION_KEYS),
         "detail": "Configured" if settings.FIELD_ENCRYPTION_KEYS
         else "Using a development key derived from SECRET_KEY. Set FIELD_ENCRYPTION_KEY."},
        {"id": "debug", "label": "Debug mode off", "ok": not settings.DEBUG,
         "detail": "Off" if not settings.DEBUG else "On. Expected in development, must be off in production."},
        {"id": "cookies", "label": "Secure cookies", "ok": bool(settings.SESSION_COOKIE_SECURE),
         "detail": "Enabled" if settings.SESSION_COOKIE_SECURE
         else "Off. Expected on http://127.0.0.1, required behind HTTPS."},
        {"id": "hosts", "label": "Allowed hosts restricted", "ok": "*" not in settings.ALLOWED_HOSTS,
         "detail": "Restricted" if "*" not in settings.ALLOWED_HOSTS else "Wildcard in ALLOWED_HOSTS"},
    ]