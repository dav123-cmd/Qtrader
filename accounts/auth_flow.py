import time

from django.conf import settings
from django.contrib.auth import login
from django.core.cache import cache
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme

from . import two_factor
from .audit import audit, client_ip
from .middleware import VERIFY_URL

IP_FAIL_LIMIT = 30
IP_WINDOW = 15 * 60


def safe_next(request, url):
    if url and url_has_allowed_host_and_scheme(
        url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return url
    return settings.LOGIN_REDIRECT_URL


def ip_blocked(request):
    return cache.get(f"login_ip:{client_ip(request)}", 0) >= IP_FAIL_LIMIT


def note_failed_login(request):
    key = f"login_ip:{client_ip(request)}"
    cache.set(key, cache.get(key, 0) + 1, IP_WINDOW)


def finish_password_login(request, user, next_url=""):
    """Call this after the password was verified. Logs in, or parks the user at the 2FA step."""
    ip = client_ip(request)
    if two_factor.is_enabled(user):
        request.session["pending_2fa"] = {
            "user_id": user.pk,
            "at": time.time(),
            "next": next_url or "",
            "backend": getattr(user, "backend", settings.AUTHENTICATION_BACKENDS[0]),
        }
        audit(user, "login_password_ok", "Waiting for second factor", ip)
        return redirect(VERIFY_URL)
    login(request, user)
    audit(user, "login_ok", "Signed in (no second factor set up)", ip)
    return redirect(safe_next(request, next_url))