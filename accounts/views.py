
from django.contrib.auth import authenticate, login, logout
from django.core.cache import cache
from django.shortcuts import render, redirect
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
import time
from . import auth_flow
from django.conf import settings
from django.contrib.auth import get_user_model, login
from django.shortcuts import redirect, render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods
from django.contrib.auth.decorators import login_required

from . import two_factor
from .audit import audit, client_ip
from .auth_flow import safe_next
from .models import AuditLog

MAX_ATTEMPTS = 5
LOCK_SECONDS = 15 * 60



@require_http_methods(["GET", "POST"])
def verify_view(request):
    cfg = settings.SECURITY
    pending = request.session.get("pending_2fa")
    user, next_url = None, ""
    if pending:
        if time.time() - pending.get("at", 0) > cfg["PENDING_2FA_SECONDS"]:
            request.session.pop("pending_2fa", None)
            return redirect(settings.LOGIN_URL)
        user = get_user_model().objects.filter(pk=pending["user_id"], is_active=True).first()
        next_url = pending.get("next", "")
    elif (request.user.is_authenticated and two_factor.is_enabled(request.user)
          and not request.session.get("2fa_ok")):
        user = request.user
        next_url = request.POST.get("next") or request.GET.get("next", "")
    if user is None:
        return redirect(settings.LOGIN_URL)

    error = ""
    if request.method == "POST":
        try:
            method = two_factor.verify_login_code(user, request.POST.get("code", ""))
        except two_factor.TwoFactorLocked as exc:
            method, error = None, str(exc)
        if method:
            if pending:
                request.session.pop("pending_2fa", None)
                login(request, user, backend=pending["backend"])
            request.session["2fa_ok"] = True
            request.session.cycle_key()
            audit(user, "login_2fa_ok", method, client_ip(request))
            return redirect(safe_next(request, next_url))
        audit(user, "login_2fa_failed", "Wrong or reused code", client_ip(request))
        error = error or "That code is not correct."
    return render(request, "accounts/verify.html", {"error": error, "next": next_url})


@login_required
@ensure_csrf_cookie
def security_center(request):
    return render(request, "settings.html")



def _ip(request):
    return request.META.get("REMOTE_ADDR")


def _audit(request, action, user=None, detail=""):
    AuditLog.objects.create(
        user=user, action=action, ip_address=_ip(request), detail=detail
    )


def login_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard:overview")

    error = None
    next_url = request.GET.get("next", "")

    if auth_flow.ip_blocked(request):
        error = "Your IP is temporarily blocked. Try again later."
        return render(
            request, "accounts/login.html", {"error": error, "next": next_url}
        )

    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        key = f"login_fail:{_ip(request)}:{username.lower()}"
        attempts = cache.get(key, 0)

        if attempts >= MAX_ATTEMPTS:
            _audit(request, "login_blocked", detail=f"username={username}")
            auth_flow.note_failed_login(request)
            error = "Too many failed attempts. Try again in 15 minutes."
        else:
            user = authenticate(request, username=username, password=password)
            if user is not None:
                cache.delete(key)
                _audit(request, "login_success", user=user)

                target = (
                    request.POST.get("next")
                    or request.GET.get("next")
                    or "dashboard:overview"
                )
                if (
                    not url_has_allowed_host_and_scheme(
                        target, allowed_hosts={request.get_host()}
                    )
                    and target != "dashboard:overview"
                ):
                    target = "dashboard:overview"

                return auth_flow.finish_password_login(request, user, target)

            cache.set(key, attempts + 1, LOCK_SECONDS)
            _audit(request, "login_failed", detail=f"username={username}")
            error = "Invalid username or password."

    return render(
        request, "accounts/login.html", {"error": error, "next": next_url}
    )


@require_POST
def logout_view(request):
    if request.user.is_authenticated:
        _audit(request, "logout", user=request.user)
    logout(request)
    return redirect("accounts:login")