from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.throttling import UserRateThrottle
from accounts.throttles import HeavyThrottle  
from market_data.models import Instrument
from market_data.providers.base import ProviderError, SymbolNotSupported

from .evidence import TIMEFRAME_SETS
from .models import Decision
from .orchestrator import CentralIntelligence


def _summary(d):
    return {
        "id": d.id,
        "created_at": d.created_at.isoformat(),
        "symbol": d.instrument.symbol,
        "trade_timeframe": d.trade_timeframe,
        "action": d.action,
        "evidence_score": d.evidence_score,
        "risk_reward": d.risk_reward,
        "data_type": d.data_type,
    }


@api_view(["POST"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def decide(request):
    symbol = str(request.data.get("symbol", "")).strip().upper()
    timeframe = str(request.data.get("trade_timeframe", "1h"))
    if not symbol:
        return Response({"detail": "symbol is required."}, status=400)
    if timeframe not in TIMEFRAME_SETS:
        return Response({"detail": f"trade_timeframe must be one of: {', '.join(TIMEFRAME_SETS)}"}, status=400)
    try:
        instrument = Instrument.objects.get(symbol=symbol, is_active=True)
    except Instrument.DoesNotExist:
        return Response({"detail": f"Unknown instrument: {symbol}"}, status=404)

    try:
        decision = CentralIntelligence().analyze(instrument, timeframe, user=request.user)
    except SymbolNotSupported as exc:
        return Response({"detail": str(exc)}, status=404)
    except ProviderError as exc:
        return Response({"detail": str(exc)}, status=502)
    return Response(decision)


@api_view(["GET"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def decisions(request):
    qs = Decision.objects.filter(user=request.user).select_related("instrument")
    symbol = request.query_params.get("symbol", "").strip().upper()
    if symbol:
        qs = qs.filter(instrument__symbol=symbol)
    try:
        limit = int(request.query_params.get("limit", 10))
    except ValueError:
        return Response({"detail": "limit must be a whole number."}, status=400)
    limit = max(1, min(limit, 50))
    return Response({"decisions": [_summary(d) for d in qs[:limit]]})


@api_view(["GET"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def decision_detail(request, pk):
    try:
        record = Decision.objects.get(pk=pk, user=request.user)
    except Decision.DoesNotExist:
        return Response({"detail": "Decision not found."}, status=404)
    payload = dict(record.payload)
    payload["id"] = record.id
    payload["created_at"] = record.created_at.isoformat()
    return Response(payload)


@api_view(["GET"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def decision_report(request, pk):
    try:
        record = Decision.objects.get(pk=pk, user=request.user)
    except Decision.DoesNotExist:
        return Response({"detail": "Decision not found."}, status=404)
    payload = record.payload
    if "report" not in payload:
        return Response(
            {"detail": "No report was stored for this decision (it was made before reports existed)."},
            status=404)
    return Response({
        "id": record.id,
        "created_at": record.created_at.isoformat(),
        "report": payload["report"],
        "text": payload.get("report_text", ""),
    })