import logging

from django.db import transaction

logger = logging.getLogger(__name__)

import ipaddress

from django.conf import settings


def client_ip(request):
    if settings.SECURITY.get("TRUST_PROXY_HEADERS"):
        parts = [p.strip() for p in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if p.strip()]
        if parts:
            try:
                return str(ipaddress.ip_address(parts[-1]))  # last hop is the one our own proxy wrote
            except ValueError:
                pass
    return request.META.get("REMOTE_ADDR") or None



def audit(user, action, detail="", ip=None):
    """Write an audit row. Adjust field names here if your AuditLog differs."""
    from .models import AuditLog
    try:
        with transaction.atomic():
            AuditLog.objects.create(user=user, action=action, detail=str(detail)[:500], ip_address=ip)
    except Exception:  # auditing must never break a request
        logger.exception("Could not write audit entry %s", action)