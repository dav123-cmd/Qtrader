"""Symmetric encryption for secrets stored in the database (Fernet, with key rotation)."""
import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger(__name__)


class DecryptionError(Exception):
    pass


def _fernet():
    keys = list(getattr(settings, "FIELD_ENCRYPTION_KEYS", []))
    if not keys:
        if not settings.SECURITY.get("ALLOW_DEV_KEY"):
            raise ImproperlyConfigured(
                "FIELD_ENCRYPTION_KEY is not set. Run: python manage.py generate_encryption_key"
            )
        logger.warning("FIELD_ENCRYPTION_KEY not set; using a development key derived from SECRET_KEY.")
        digest = hashlib.sha256(settings.SECRET_KEY.encode()).digest()
        keys = [base64.urlsafe_b64encode(digest).decode()]
    return MultiFernet([Fernet(k.encode()) for k in keys])


def encrypt_text(plain: str) -> str:
    return _fernet().encrypt(plain.encode("utf-8")).decode("ascii")


def decrypt_text(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError) as exc:
        raise DecryptionError("Could not decrypt value (wrong or missing key).") from exc


def rotate_token(token: str) -> str:
    """Re-encrypt a token with the primary (first) key."""
    try:
        return _fernet().rotate(token.encode("ascii")).decode("ascii")
    except (InvalidToken, ValueError) as exc:
        raise DecryptionError("Could not rotate value (wrong or missing key).") from exc