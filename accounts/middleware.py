import time
from urllib.parse import quote

from django.conf import settings
from django.contrib.auth import logout
from django.http import JsonResponse
from django.shortcuts import redirect
from django.utils import timezone

from .audit import client_ip

VERIFY_URL = "/accounts/verify/"
VERIFY_ALLOWED = ("/static/", "/accounts/verify/", "/accounts/logout/", "/accounts/login/")
SETUP_ALLOWED = VERIFY_ALLOWED + ("/settings/", "/api/security/")

CSP = (
    "default-src 'self'; "
    "script-src 'self' https://cdnjs.cloudflare.com; "
    "style-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com; "
    "font-src 'self' https://cdnjs.cloudflare.com data:; "
    "img-src 'self' data:; "
    "connect-src 'self' wss://ws.kraken.com; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)


def _is_api(request):
    return request.path.startswith("/api/")


class IdleTimeoutMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            limit = settings.SECURITY["IDLE_TIMEOUT_MINUTES"] * 60
            now = time.time()
            last = request.session.get("last_activity")
            if last and now - last > limit:
                logout(request)
                if _is_api(request):
                    return JsonResponse({"detail": "Session expired.", "code": "session_expired"}, status=401)
                return redirect(f"{settings.LOGIN_URL}?next={quote(request.path)}")
            if not last or now - last > 60:
                request.session["last_activity"] = now
        return self.get_response(request)


class TwoFactorMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def _deny(self, request, kind):
        if _is_api(request):
            detail = ("Two-factor verification required." if kind == "verify"
                      else "Set up two-factor authentication first.")
            return JsonResponse({"detail": detail, "code": f"2fa_{kind}"}, status=403)
        if kind == "verify":
            return redirect(f"{VERIFY_URL}?next={quote(request.get_full_path())}")
        return redirect("/settings/?required=1")

    def __call__(self, request):
        user = request.user
        if user.is_authenticated:
            from .models import TwoFactorProfile
            enabled = TwoFactorProfile.objects.filter(user=user, enabled=True).exists()
            if enabled:
                if not request.session.get("2fa_ok") and not request.path.startswith(VERIFY_ALLOWED):
                    return self._deny(request, "verify")
            elif settings.SECURITY["REQUIRE_2FA"] and not request.path.startswith(SETUP_ALLOWED):
                return self._deny(request, "setup")
        return self.get_response(request)


class SessionTrackingMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        user = getattr(request, "user", None)
        key = request.session.session_key if hasattr(request, "session") else None
        if user is not None and user.is_authenticated and key:
            if time.time() - request.session.get("tracked_at", 0) > 60:
                from .models import UserSession
                UserSession.objects.update_or_create(
                    session_key=key,
                    defaults={
                        "user": user,
                        "ip_address": client_ip(request),
                        "user_agent": request.META.get("HTTP_USER_AGENT", "")[:200],
                        "last_seen": timezone.now(),
                    },
                )
                request.session["tracked_at"] = time.time()
        return response


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        header = ("Content-Security-Policy" if settings.SECURITY.get("CSP_ENFORCE", True)
                  else "Content-Security-Policy-Report-Only")
        response.headers.setdefault(header, CSP)
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return response