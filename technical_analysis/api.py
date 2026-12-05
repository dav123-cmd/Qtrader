from rest_framework.decorators import api_view
from rest_framework.response import Response

from market_data.constants import Timeframe
from market_data.models import Instrument
from market_data.providers.base import ProviderError, SymbolNotSupported

from .services import (analyze_instrument, multi_timeframe_for_instrument,
                       structure_for_instrument)

DEFAULT_MTF = "1d,4h,1h,15m"


def _parse_symbol_limit(request):
    """Returns (instrument, limit, None) or (None, None, error_response)."""
    symbol = request.query_params.get("symbol", "").strip().upper()
    if not symbol:
        return None, None, Response({"detail": "symbol is required."}, status=400)
    try:
        instrument = Instrument.objects.get(symbol=symbol, is_active=True)
    except Instrument.DoesNotExist:
        return None, None, Response({"detail": f"Unknown instrument: {symbol}"}, status=404)
    try:
        limit = int(request.query_params.get("limit", 300))
    except ValueError:
        return None, None, Response({"detail": "limit must be a whole number."}, status=400)
    if not 50 <= limit <= 720:
        return None, None, Response({"detail": "limit must be between 50 and 720."}, status=400)
    return instrument, limit, None


def _parse_timeframe(request):
    try:
        return Timeframe(request.query_params.get("timeframe", "1h")), None
    except ValueError:
        allowed = ", ".join(t.value for t in Timeframe)
        return None, Response({"detail": f"timeframe must be one of: {allowed}"}, status=400)


def _run(call, *args, **kwargs):
    try:
        return Response(call(*args, **kwargs))
    except SymbolNotSupported as exc:
        return Response({"detail": str(exc)}, status=404)
    except ProviderError as exc:
        return Response({"detail": str(exc)}, status=502)


@api_view(["GET"])
def analyze(request):
    instrument, limit, error = _parse_symbol_limit(request)
    if error:
        return error
    timeframe, error = _parse_timeframe(request)
    if error:
        return error
    return _run(analyze_instrument, instrument, timeframe, limit=limit)


@api_view(["GET"])
def structure(request):
    instrument, limit, error = _parse_symbol_limit(request)
    if error:
        return error
    timeframe, error = _parse_timeframe(request)
    if error:
        return error
    try:
        strength = int(request.query_params.get("strength", 3))
    except ValueError:
        return Response({"detail": "strength must be a whole number."}, status=400)
    if not 1 <= strength <= 10:
        return Response({"detail": "strength must be between 1 and 10."}, status=400)
    return _run(structure_for_instrument, instrument, timeframe, limit=limit, strength=strength)


@api_view(["GET"])
def multi_timeframe(request):
    instrument, limit, error = _parse_symbol_limit(request)
    if error:
        return error
    names = [n.strip() for n in request.query_params.get("timeframes", DEFAULT_MTF).split(",") if n.strip()]
    try:
        timeframes = list(dict.fromkeys(Timeframe(n) for n in names))  # unique, keeps order
    except ValueError:
        allowed = ", ".join(t.value for t in Timeframe)
        return Response({"detail": f"timeframes must come from: {allowed}"}, status=400)
    if not 2 <= len(timeframes) <= 6:
        return Response({"detail": "Provide between 2 and 6 different timeframes."}, status=400)
    return _run(multi_timeframe_for_instrument, instrument, timeframes, limit=limit)