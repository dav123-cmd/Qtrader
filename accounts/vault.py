"""Write-only encrypted vault for secrets such as broker API keys."""
import re

from .audit import audit
from .crypto import decrypt_text, encrypt_text
from .models import StoredSecret

NAME_RE = re.compile(r"^[a-z0-9_.-]{2,60}$")
MAX_VALUE = 4096


class VaultError(Exception):
    pass


def save_secret(user, name, value, ip=None):
    name = (name or "").strip().lower()
    value = value or ""
    if not NAME_RE.match(name):
        raise VaultError("Name must be 2-60 characters: lowercase letters, digits, dot, dash, underscore.")
    if not value.strip() or len(value) > MAX_VALUE:
        raise VaultError(f"Value must be 1-{MAX_VALUE} characters.")
    hint = value[-4:] if len(value) >= 12 else ""  # short secrets get no hint
    StoredSecret.objects.update_or_create(
        user=user, name=name, defaults={"ciphertext": encrypt_text(value), "hint": hint},
    )
    audit(user, "secret_saved", name, ip)  # the value is never logged
    return name


def get_secret(user, name):
    """Server-side use only (for example a broker client). Never expose this through an API."""
    row = StoredSecret.objects.filter(user=user, name=name).first()
    return decrypt_text(row.ciphertext) if row else None


def delete_secret(user, name, ip=None):
    deleted, _ = StoredSecret.objects.filter(user=user, name=name).delete()
    if deleted:
        audit(user, "secret_deleted", name, ip)
    return bool(deleted)


def list_secrets(user):
    return [
        {"name": r.name, "hint": r.hint, "updated_at": r.updated_at.isoformat()}
        for r in StoredSecret.objects.filter(user=user)
    ]