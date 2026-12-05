import time

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.core.cache import cache
from django.utils import timezone
from rest_framework.decorators import api_view, authentication_classes, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from accounts import auth_flow, two_factor
from accounts.audit import audit, client_ip
from accounts.throttles import SensitiveThrottle

User = get_user_model()
MAX_FAILS = 5
LOCK_SECONDS = 15 * 60
OPEN = [authentication_classes([]), permission_classes([AllowAny])]
THROTTLES = [UserRateThrottle, SensitiveThrottle]


def _fail_key(username):
    return f"desk_login_fail:{username.lower()}"


def _locked(username):
    return cache.get(_fail_key(username), 0) >= MAX_FAILS


def _note_fail(username):
    cache.set(_fail_key(username), cache.get(_fail_key(username), 0) + 1, LOCK_SECONDS)


def _from_desktop(request):
    return request.headers.get("X-QTX-Client") == "desktop"


def _bad(message, status=400, code=None):
    body = {"detail": message}
    if code:
        body["code"] = code
    return Response(body, status=status)


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes(THROTTLES)
def login_view(request):
    if not _from_desktop(request):
        return _bad("Unsupported client.")
    http = request._request
    username = str(request.data.get("username", "")).strip()
    password = str(request.data.get("password", ""))
    if auth_flow.ip_blocked(http) or _locked(username):
        return _bad("Too many failed attempts. Try again later.", 429)

    user = authenticate(http, username=username, password=password)
    if user is None or not user.is_active:
        auth_flow.note_failed_login(http)
        _note_fail(username)
        existing = User.objects.filter(username=username).first()
        if existing:
            audit(existing, "desktop_login_failed", "Wrong password", client_ip(http))
        return _bad("Incorrect username or password.")

    cache.delete(_fail_key(username))
    if two_factor.is_enabled(user):
        http.session["pending_2fa"] = {
            "user_id": user.pk, "at": time.time(), "next": "",
            "backend": getattr(user, "backend", settings.AUTHENTICATION_BACKENDS[0]),
        }
        audit(user, "desktop_password_ok", "Waiting for second factor", client_ip(http))
        return Response({"status": "2fa_required"})
    login(http, user)
    audit(user, "desktop_login_ok", "Signed in (no second factor set up)", client_ip(http))
    return Response({"status": "ok", "two_factor_enabled": False,
                     "two_factor_setup_required": bool(settings.SECURITY["REQUIRE_2FA"])})


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes(THROTTLES)
def verify_view(request):
    if not _from_desktop(request):
        return _bad("Unsupported client.")
    http = request._request
    pending = http.session.get("pending_2fa")
    if not pending:
        return _bad("No sign-in in progress.")
    if time.time() - pending.get("at", 0) > settings.SECURITY["PENDING_2FA_SECONDS"]:
        http.session.pop("pending_2fa", None)
        return _bad("Sign-in timed out. Start again.", code="pending_expired")
    user = User.objects.filter(pk=pending["user_id"], is_active=True).first()
    if user is None:
        return _bad("No sign-in in progress.")
    try:
        method = two_factor.verify_login_code(user, request.data.get("code", ""))
    except two_factor.TwoFactorLocked as exc:
        return _bad(str(exc), 429)
    if method is None:
        audit(user, "desktop_login_2fa_failed", "Wrong or reused code", client_ip(http))
        return _bad("That code is not correct.")
    http.session.pop("pending_2fa", None)
    login(http, user, backend=pending["backend"])
    http.session["2fa_ok"] = True
    http.session.cycle_key()
    audit(user, "desktop_login_2fa_ok", method, client_ip(http))
    return Response({"status": "ok", "method": method})


@api_view(["POST"])
def logout_view(request):
    audit(request.user, "desktop_logout", "", client_ip(request._request))
    logout(request._request)
    return Response({"status": "ok"})


@api_view(["GET"])
def me_view(request):
    return Response({"username": request.user.get_username(),
                     "two_factor": two_factor.is_enabled(request.user),
                     "server_time": timezone.now().isoformat()})