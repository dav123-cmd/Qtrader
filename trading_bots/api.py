from rest_framework.decorators import api_view, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from .rules import RulesError, update_rules
from accounts.audit import client_ip
from accounts.throttles import SensitiveThrottle

from .data import BotError, bots_state, change_automation, change_mirror


@api_view(["GET"])
def state(request):
    return Response(bots_state(request.user))


@api_view(["POST"])
@throttle_classes([UserRateThrottle, SensitiveThrottle])
def automation(request):
    try:
        change_automation(request.user, request.data.get("enabled"), request.data.get("phrase", ""),
                          request.data.get("code", ""), client_ip(request._request))
    except BotError as exc:
        return Response({"detail": str(exc)}, status=400)
    return Response(bots_state(request.user))

@api_view(["PUT"])
@throttle_classes([UserRateThrottle, SensitiveThrottle])
def bot_rules(request):
    try:
        update_rules(request.user, request.data, client_ip(request._request))
    except RulesError as exc:
        return Response({"detail": str(exc)}, status=400)
    return Response(bots_state(request.user))

@api_view(["POST"])
@throttle_classes([UserRateThrottle, SensitiveThrottle])
def mirror(request):
    try:
        change_mirror(request.user, request.data.get("enabled"), request.data.get("connection_id"),
                      request.data.get("phrase", ""), request.data.get("code", ""), client_ip(request._request))
    except BotError as exc:
        return Response({"detail": str(exc)}, status=400)
    return Response(bots_state(request.user))