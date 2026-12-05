from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.throttling import UserRateThrottle
from accounts.throttles import HeavyThrottle 
from . import service
from .service import RiskError


def _ip(request):
    return request.META.get("REMOTE_ADDR")


@api_view(["GET"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def overview(request):
    return Response(service.risk_overview(request.user))


@api_view(["POST"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def emergency_stop(request):
    service.engage_kill_switch(request.user, "Emergency stop pressed on the Risk Management page.", ip=_ip(request))
    return Response(service.risk_overview(request.user))


@api_view(["POST"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def resume(request):
    if request.data.get("confirm") is not True:
        return Response({"detail": "Resuming trading needs confirm: true."}, status=400)
    service.resume_trading(request.user, ip=_ip(request))
    return Response(service.risk_overview(request.user))


@api_view(["POST"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def reset_streak(request):
    service.reset_loss_streak(request.user, ip=_ip(request))
    return Response(service.risk_overview(request.user))


@api_view(["POST"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def account(request):
    if request.data.get("confirm") is not True:
        return Response({"detail": "Resetting the account needs confirm: true. It also resets peak equity and the loss streak."},
                        status=400)
    equity = request.data.get("equity")
    if isinstance(equity, bool) or not isinstance(equity, (int, float)):
        return Response({"detail": "equity must be a number."}, status=400)
    try:
        service.reset_account(request.user, float(equity), ip=_ip(request))
    except RiskError as exc:
        return Response({"detail": str(exc)}, status=400)
    return Response(service.risk_overview(request.user))


@api_view(["PUT"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def limits(request):
    try:
        service.update_limits(request.user, request.data.get("overrides"), ip=_ip(request))
    except RiskError as exc:
        return Response({"detail": str(exc)}, status=400)
    return Response(service.risk_overview(request.user))