from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from . import session_tools, two_factor, vault
from .audit import audit, client_ip
from .checks import security_checks
from .models import AuditLog, TwoFactorProfile, UserSession
from .throttles import SensitiveThrottle

from django.conf import settings

SENS = [UserRateThrottle, SensitiveThrottle]


def _err(message, status=400):
    return Response({"detail": message}, status=status)


@api_view(["GET"])
def overview(request):
    user = request.user
    profile = TwoFactorProfile.objects.filter(user=user).first()
    enabled = bool(profile and profile.enabled)
    return Response({
        "two_factor": {
            "enabled": enabled,
            "required": settings.SECURITY["REQUIRE_2FA"],
            "confirmed_at": profile.confirmed_at.isoformat() if enabled and profile.confirmed_at else None,
            "recovery_remaining": len(profile.recovery_hashes) if enabled else 0,
        },
        "sessions": len(session_tools.active_sessions(user)),
        "secrets": vault.list_secrets(user),
        "checks": security_checks(user),
        "idle_timeout_minutes": settings.SECURITY["IDLE_TIMEOUT_MINUTES"],
    })


@api_view(["POST"])
@throttle_classes(SENS)
def tfa_setup(request):
    try:
        return Response(two_factor.begin_setup(request.user))
    except two_factor.TwoFactorError as exc:
        return _err(str(exc))


@api_view(["POST"])
@throttle_classes(SENS)
def tfa_confirm(request):
    try:
        codes = two_factor.confirm_setup(request.user, request.data.get("code", ""))
    except two_factor.TwoFactorLocked as exc:
        return _err(str(exc), 429)
    except two_factor.TwoFactorError as exc:
        return _err(str(exc))
    request.session["2fa_ok"] = True
    request.session.cycle_key()
    return Response({"enabled": True, "recovery_codes": codes})


@api_view(["POST"])
@throttle_classes(SENS)
def tfa_disable(request):
    try:
        two_factor.disable(request.user, request.data.get("password", ""), request.data.get("code", ""))
    except two_factor.TwoFactorLocked as exc:
        return _err(str(exc), 429)
    except two_factor.TwoFactorError as exc:
        return _err(str(exc))
    request.session.pop("2fa_ok", None)
    return Response({"enabled": False})


@api_view(["POST"])
@throttle_classes(SENS)
def tfa_recovery(request):
    try:
        codes = two_factor.regenerate_recovery(request.user, request.data.get("code", ""))
    except two_factor.TwoFactorLocked as exc:
        return _err(str(exc), 429)
    except two_factor.TwoFactorError as exc:
        return _err(str(exc))
    return Response({"recovery_codes": codes})


def _session_row(row, current_key):
    return {
        "id": row.pk,
        "ip": row.ip_address,
        "user_agent": row.user_agent[:120],
        "created_at": row.created_at.isoformat(),
        "last_seen": row.last_seen.isoformat(),
        "current": row.session_key == current_key,
    }


@api_view(["GET"])
def sessions_list(request):
    key = request.session.session_key
    rows = session_tools.active_sessions(request.user)
    return Response({"results": [_session_row(r, key) for r in rows]})


@api_view(["POST"])
@throttle_classes(SENS)
def session_revoke(request, pk):
    row = UserSession.objects.filter(pk=pk, user=request.user).first()
    if row is None:
        return _err("Session not found.", 404)
    if row.session_key == request.session.session_key:
        return _err("This is your current session. Use sign out instead.")
    session_tools.revoke(row)
    audit(request.user, "session_revoked", f"id {pk}", client_ip(request))
    return Response({"revoked": 1})


@api_view(["POST"])
@throttle_classes(SENS)
def sessions_revoke_others(request):
    count = session_tools.revoke_others(request.user, request.session.session_key)
    audit(request.user, "sessions_revoked_others", f"{count} sessions", client_ip(request))
    return Response({"revoked": count})


@api_view(["POST"])
@throttle_classes(SENS)
def change_password(request):
    user = request.user
    if not user.check_password(request.data.get("current_password", "")):
        return _err("Current password is not correct.")
    new = request.data.get("new_password", "")
    try:
        validate_password(new, user)
    except ValidationError as exc:
        return Response({"detail": " ".join(exc.messages)}, status=400)
    user.set_password(new)
    user.save()
    update_session_auth_hash(request, user)  # keeps this session, invalidates the others
    session_tools.revoke_others(user, request.session.session_key)
    audit(user, "password_changed", "Other sessions signed out", client_ip(request))
    return Response({"changed": True})


@api_view(["GET", "PUT"])
@throttle_classes(SENS)
def secrets_view(request):
    if request.method == "PUT":
        try:
            name = vault.save_secret(request.user, request.data.get("name"), request.data.get("value"),
                                     client_ip(request))
        except vault.VaultError as exc:
            return _err(str(exc))
        return Response({"saved": name})
    return Response({"results": vault.list_secrets(request.user)})


@api_view(["DELETE"])
@throttle_classes(SENS)
def secret_detail(request, name):
    if not vault.delete_secret(request.user, name, client_ip(request)):
        return _err("Secret not found.", 404)
    return Response({"deleted": name})


@api_view(["GET"])
def audit_list(request):
    qs = AuditLog.objects.filter(user=request.user).order_by("-pk")
    prefix = (request.query_params.get("prefix") or "").strip()
    if prefix:
        qs = qs.filter(action__startswith=prefix)
    try:
        limit = max(1, min(int(request.query_params.get("limit", 50)), 200))
    except ValueError:
        limit = 50
    rows = [
        {"id": r.pk, "action": r.action, "detail": getattr(r, "detail", ""),
         "ip": getattr(r, "ip_address", None),
         "at": (getattr(r, "created_at", None).isoformat() if getattr(r, "created_at", None) else None)}
        for r in qs[:limit]
    ]
    return Response({"results": rows})