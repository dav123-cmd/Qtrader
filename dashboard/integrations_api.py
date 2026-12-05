from rest_framework.decorators import api_view, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from accounts.throttles import SensitiveThrottle

from .integrations_data import build_integrations, run_test


@api_view(["GET"])
def integrations(request):
    return Response(build_integrations(request.user))


@api_view(["POST"])
@throttle_classes([UserRateThrottle, SensitiveThrottle])
def integrations_test(request):
    try:
        return Response(run_test(request.user, request.data.get("target", "")))
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=400)