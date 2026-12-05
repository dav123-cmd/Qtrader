from rest_framework.decorators import api_view
from rest_framework.response import Response

from .constants import Timeframe
from .models import Instrument
from .providers.base import ProviderError, SymbolNotSupported
from .providers.registry import get_provider
from .services import MarketDataService


def _get_instrument(request):
    symbol = request.query_params.get("symbol", "").strip().upper()
    if not symbol:
        return None, Response({"detail": "symbol is required."}, status=400)
    try:
        return Instrument.objects.get(symbol=symbol, is_active=True), None
    except Instrument.DoesNotExist:
        return None, Response({"detail": f"Unknown instrument: {symbol}"}, status=404)


@api_view(["GET"])
def instruments(request):
    qs = Instrument.objects.filter(is_active=True)
    market = request.query_params.get("market")
    if market:
        qs = qs.filter(market=market)
    return Response({"instruments": [
        {"symbol": i.symbol, "name": i.name, "market": i.market} for i in qs
    ]})


@api_view(["GET"])
def candles(request):
    instrument, error = _get_instrument(request)
    if error:
        return error

    try:
        timeframe = Timeframe(request.query_params.get("timeframe", "1h"))
    except ValueError:
        allowed = ", ".join(t.value for t in Timeframe)
        return Response({"detail": f"timeframe must be one of: {allowed}"}, status=400)

    try:
        limit = int(request.query_params.get("limit", 200))
    except ValueError:
        return Response({"detail": "limit must be a whole number."}, status=400)
    if not 1 <= limit <= 720:
        return Response({"detail": "limit must be between 1 and 720."}, status=400)

    try:
        result = MarketDataService().get_candles(instrument, timeframe, limit=limit)
    except SymbolNotSupported as exc:
        return Response({"detail": str(exc)}, status=404)
    except ProviderError as exc:
        return Response({"detail": str(exc)}, status=502)

    return Response({
        "symbol": result.symbol,
        "timeframe": result.timeframe,
        "source": result.source,
        "data_type": result.data_type,          # historical or sample (closed candles)
        "feed": get_provider(result.source).data_type.value,
        "from_cache": result.from_cache,
        "validation": {"issues": result.report.issues, "gaps": len(result.report.gaps)},
        "candles": [
            {"t": c.timestamp.isoformat(), "o": c.open, "h": c.high,
             "l": c.low, "c": c.close, "v": c.volume}
            for c in result.candles
        ],
    })


@api_view(["GET"])
def quote(request):
    instrument, error = _get_instrument(request)
    if error:
        return error
    try:
        q = MarketDataService().get_quote(instrument)
    except SymbolNotSupported as exc:
        return Response({"detail": str(exc)}, status=404)
    except ProviderError as exc:
        return Response({"detail": str(exc)}, status=502)
    return Response({
        "symbol": instrument.symbol, "price": q.price, "bid": q.bid, "ask": q.ask,
        "timestamp": q.timestamp.isoformat(), "data_type": q.data_type.value,
    })