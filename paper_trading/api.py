from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.throttling import UserRateThrottle
from accounts.throttles import HeavyThrottle 
from central_intelligence.models import Decision

from . import service
from .service import PaperError


def _call(request, function, *args, **kwargs):
    try:
        position = function(request.user, *args, **kwargs)
    except LookupError as exc:
        return Response({"detail": str(exc)}, status=404)
    except PaperError as exc:
        return Response({"detail": str(exc)}, status=400)
    return Response(service.position_dict(position))


@api_view(["GET"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def overview(request):
    return Response(service.overview(request.user))


@api_view(["POST"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def propose(request):
    decision = Decision.objects.filter(pk=request.data.get("decision_id"), user=request.user) \
        .select_related("instrument").first() if isinstance(request.data.get("decision_id"), int) else None
    if decision is None:
        return Response({"detail": "Decision not found."}, status=404)
    try:
        position = service.propose(request.user, decision)
    except PaperError as exc:
        return Response({"detail": str(exc)}, status=400)
    return Response(service.position_dict(position), status=201)


@api_view(["POST"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def approve(request, pk):
    return _call(request, service.approve, pk, size_scale=request.data.get("size_scale", 1.0))


@api_view(["POST"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def reject(request, pk):
    return _call(request, service.reject, pk)


@api_view(["POST"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def ignore(request, pk):
    return _call(request, service.ignore, pk)


@api_view(["POST"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def cancel(request, pk):
    return _call(request, service.cancel, pk)


@api_view(["POST"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def close(request, pk):
    return _call(request, service.close_position, pk)


@api_view(["POST"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def close_all(request):
    if request.data.get("confirm") is not True:
        return Response({"detail": "close-all needs confirm: true."}, status=400)
    return Response(service.close_all(request.user))


@api_view(["PUT"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def automation(request):
    enabled = request.data.get("automation_enabled")
    if not isinstance(enabled, bool):
        return Response({"detail": "automation_enabled must be true or false."}, status=400)
    
    if enabled:
        return Response({"detail": "Turning automation on needs a typed phrase and an authenticator code. "
                                   "Use the Trading Bots page."}, status=400)
    
    service.set_automation(request.user, enabled, ip=request.META.get("REMOTE_ADDR"))
    return Response(service.overview(request.user))