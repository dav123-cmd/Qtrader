from django.conf import settings
from rest_framework.permissions import SAFE_METHODS
from rest_framework.throttling import UserRateThrottle

_RATES = settings.SECURITY["RATES"]


class _WritesOnly(UserRateThrottle):
    """Throttles POST/PUT/PATCH/DELETE only; reads are never limited by these classes."""

    def allow_request(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        return super().allow_request(request, view)


class SensitiveThrottle(_WritesOnly):
    scope = "sensitive"
    rate = _RATES["sensitive"]


class HeavyThrottle(_WritesOnly):
    scope = "heavy"
    rate = _RATES["heavy"]


class ChatThrottle(_WritesOnly):
    scope = "chat"
    rate = _RATES["chat"]