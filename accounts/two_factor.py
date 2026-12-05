"""TOTP two-factor authentication with single-use recovery codes."""
import hashlib
import hmac
import logging
import secrets
import time

import pyotp
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from .audit import audit
from .crypto import DecryptionError, decrypt_text, encrypt_text
from .models import TwoFactorProfile

logger = logging.getLogger(__name__)
STEP_SECONDS = 30


class TwoFactorError(Exception):
    pass


class TwoFactorLocked(TwoFactorError):
    pass


def _cfg():
    return settings.SECURITY


def lock_message():
    return f"Too many wrong codes. Try again in {_cfg()['LOCK_MINUTES']} minutes."


# ---- lockout -------------------------------------------------------------
def _fail_key(user):
    return f"2fa_fail:{user.pk}"


def _lock_key(user):
    return f"2fa_lock:{user.pk}"


def is_locked(user):
    return bool(cache.get(_lock_key(user)))


def record_failure(user):
    ttl = _cfg()["LOCK_MINUTES"] * 60
    count = cache.get(_fail_key(user), 0) + 1
    cache.set(_fail_key(user), count, ttl)
    if count >= _cfg()["MAX_CODE_FAILURES"]:
        cache.set(_lock_key(user), 1, ttl)
        cache.delete(_fail_key(user))
        audit(user, "2fa_locked", "Too many wrong codes")


def clear_failures(user):
    cache.delete(_fail_key(user))


# ---- helpers -------------------------------------------------------------
def is_enabled(user):
    return TwoFactorProfile.objects.filter(user=user, enabled=True).exists()


def get_profile(user):
    profile, _ = TwoFactorProfile.objects.get_or_create(user=user)
    return profile


def match_totp(secret, code, last_step=0, now=None):
    """Return the matching time step, or None. Steps at or before last_step are rejected (replay)."""
    digits = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(digits) != 6 or not secret:
        return None
    now = time.time() if now is None else now
    window = _cfg()["TOTP_WINDOW"]
    totp = pyotp.TOTP(secret)
    current = int(now // STEP_SECONDS)
    for step in range(current - window, current + window + 1):
        if step <= last_step or step < 0:
            continue
        if secrets.compare_digest(totp.at(step * STEP_SECONDS), digits):
            return step
    return None


def _norm_recovery(code):
    return "".join(ch for ch in str(code).lower() if ch.isalnum())


def _hash_recovery(code):
    return hmac.new(settings.SECRET_KEY.encode(), _norm_recovery(code).encode(), hashlib.sha256).hexdigest()


def new_recovery_codes(count=None):
    count = count or _cfg()["RECOVERY_CODE_COUNT"]
    codes = []
    for _ in range(count):
        raw = secrets.token_hex(6)  # 12 hex chars, 48 bits
        codes.append("-".join(raw[i:i + 4] for i in (0, 4, 8)))
    return codes


def qr_data_uri(uri):
    """Optional QR image. Returns '' if segno is missing or fails; the manual key always works."""
    try:
        import segno
        return segno.make(uri, error="m").svg_data_uri(scale=4, border=2)
    except Exception:
        logger.warning("QR rendering failed; falling back to manual key.", exc_info=True)
        return ""


# ---- setup ---------------------------------------------------------------
def begin_setup(user):
    profile = get_profile(user)
    if profile.enabled:
        raise TwoFactorError("Two-factor authentication is already enabled.")
    secret = pyotp.random_base32()
    profile.pending_secret_encrypted = encrypt_text(secret)
    profile.save(update_fields=["pending_secret_encrypted"])
    uri = pyotp.TOTP(secret).provisioning_uri(name=user.email or user.username, issuer_name=_cfg()["ISSUER"])
    return {"secret": secret, "uri": uri, "qr": qr_data_uri(uri)}


def confirm_setup(user, code, now=None):
    if is_locked(user):
        raise TwoFactorLocked(lock_message())
    profile = get_profile(user)
    if profile.enabled:
        raise TwoFactorError("Two-factor authentication is already enabled.")
    if not profile.pending_secret_encrypted:
        raise TwoFactorError("Start setup first.")
    secret = decrypt_text(profile.pending_secret_encrypted)
    step = match_totp(secret, code, 0, now)
    if step is None:
        record_failure(user)
        raise TwoFactorError("That code is not correct. Check the time on your phone and try again.")
    codes = new_recovery_codes()
    profile.secret_encrypted = profile.pending_secret_encrypted
    profile.pending_secret_encrypted = ""
    profile.enabled = True
    profile.last_step = step
    profile.recovery_hashes = [_hash_recovery(c) for c in codes]
    profile.confirmed_at = timezone.now()
    profile.save()
    clear_failures(user)
    audit(user, "2fa_enabled", "Authenticator app confirmed")
    return codes


# ---- verification --------------------------------------------------------
def verify_login_code(user, code, now=None):
    """Return 'totp', 'recovery' or None. Raises TwoFactorLocked while locked out."""
    if is_locked(user):
        raise TwoFactorLocked(lock_message())
    compact = "".join(str(code or "").split())
    method = None
    with transaction.atomic():
        profile = TwoFactorProfile.objects.select_for_update().filter(user=user, enabled=True).first()
        if profile is None:
            raise TwoFactorError("Two-factor authentication is not enabled.")
        if compact.isdigit() and len(compact) == 6:
            try:
                secret = decrypt_text(profile.secret_encrypted)
            except DecryptionError:
                logger.error("2FA secret for user %s cannot be decrypted; run reset_2fa.", user.pk)
                secret = None
            step = match_totp(secret, compact, profile.last_step, now)
            if step is not None:
                profile.last_step = step
                profile.save(update_fields=["last_step"])
                method = "totp"
        elif compact:
            digest = _hash_recovery(compact)
            remaining = [h for h in profile.recovery_hashes if not hmac.compare_digest(h, digest)]
            if len(remaining) != len(profile.recovery_hashes):
                profile.recovery_hashes = remaining
                profile.save(update_fields=["recovery_hashes"])
                method = "recovery"
    if method:
        clear_failures(user)
        if method == "recovery":
            audit(user, "2fa_recovery_used", f"{recovery_remaining(user)} codes left")
    else:
        record_failure(user)
    return method


def recovery_remaining(user):
    profile = TwoFactorProfile.objects.filter(user=user, enabled=True).first()
    return len(profile.recovery_hashes) if profile else 0


def regenerate_recovery(user, code, now=None):
    if verify_login_code(user, code, now) is None:
        raise TwoFactorError("That code is not correct.")
    codes = new_recovery_codes()
    TwoFactorProfile.objects.filter(user=user).update(recovery_hashes=[_hash_recovery(c) for c in codes])
    audit(user, "2fa_recovery_regenerated", "New recovery codes issued")
    return codes


def disable(user, password, code, now=None):
    if not user.check_password(password or ""):
        raise TwoFactorError("Password is not correct.")
    if verify_login_code(user, code, now) is None:
        raise TwoFactorError("That code is not correct.")
    reset_for_user(user)
    audit(user, "2fa_disabled", "Disabled with password and code")


def reset_for_user(user):
    """Used by disable() and the reset_2fa command."""
    TwoFactorProfile.objects.filter(user=user).update(
        enabled=False, secret_encrypted="", pending_secret_encrypted="",
        recovery_hashes=[], last_step=0, confirmed_at=None,
    )
    clear_failures(user)
    cache.delete(_lock_key(user))