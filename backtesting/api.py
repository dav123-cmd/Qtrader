import logging
from datetime import datetime, timezone
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.throttling import UserRateThrottle
from accounts.throttles import HeavyThrottle 
from rest_framework.decorators import api_view
from rest_framework.response import Response

from risk_management.limits import PROFILES
from trading_strategies.strategies import SPECS

from .grids import GRIDS
from .models import BacktestRun
from .tasks import run_backtest_task

logger = logging.getLogger(__name__)


def _date(value, label):
    if value in (None, ""):
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        raise ValueError(f"{label} must be a date like 2026-01-31.")
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).isoformat()


def _number(data, key, default, low, high, whole=False):
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high \
            or (whole and int(value) != value):
        raise ValueError(f"{key} must be {'a whole number' if whole else 'a number'} between {low} and {high}.")
    return int(value) if whole else float(value)


def _clean(data):
    kind = data.get("kind", "replay")
    if kind not in ("replay", "walk_forward"):
        raise ValueError("kind must be replay or walk_forward.")
    strategy = data.get("strategy")
    if strategy not in GRIDS:
        raise ValueError(f"strategy must be one of: {', '.join(GRIDS)}.")
    variant = data.get("variant", "default")
    if variant not in {s.variant for s in SPECS if s.key == strategy}:
        raise ValueError("Unknown variant for that strategy.")
    profile = data.get("profile", "moderate")
    if profile not in PROFILES:
        raise ValueError(f"profile must be one of: {', '.join(PROFILES)}.")
    start, end = _date(data.get("start"), "start"), _date(data.get("end"), "end")
    if start and end and datetime.fromisoformat(start) >= datetime.fromisoformat(end):
        raise ValueError("start must be before end.")
    instruments = data.get("instruments")
    if instruments is not None and (not isinstance(instruments, list) or len(instruments) > 40
                                    or any(not isinstance(s, str) or len(s) > 20 for s in instruments)):
        raise ValueError("instruments must be a list of symbols.")
    config = {
        "strategy": strategy, "variant": variant, "profile": profile,
        "start_equity": _number(data, "start_equity", 10000, 100, 10_000_000), "start": start, "end": end,
        "instruments": instruments, "min_candles": 600,
        "train_candles": _number(data, "train_candles", 2000, 100, 20000, whole=True),
        "test_candles": _number(data, "test_candles", 500, 100, 20000, whole=True),
        "cost_r": _number(data, "cost_r", 0.05, 0, 1),
    }
    return kind, strategy, config


def _summary(run):
    results = run.results or {}
    headline = None
    if run.status == "completed" and run.kind == "replay":
        m = results.get("metrics", {})
        headline = {"return_pct": m.get("total_return_pct"), "max_drawdown_pct": m.get("max_drawdown_pct"),
                    "trades": m.get("trades")}
    elif run.status == "completed":
        headline = {"verdict": results.get("verdict"), "oos_trades": (results.get("oos") or {}).get("trades"),
                    "oos_mean_r": (results.get("oos") or {}).get("mean_r")}
    return {"id": run.id, "kind": run.kind, "strategy": run.strategy, "status": run.status, "error": run.error,
            "created_at": run.created_at.isoformat(),
            "finished_at": run.finished_at.isoformat() if run.finished_at else None, "headline": headline}


@api_view(["GET"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def strategies(request):
    names = {s.key: s.name for s in SPECS}
    return Response({
        "strategies": [{"key": key, "name": names[key], "grid": GRIDS[key],
                        "variants": [s.variant for s in SPECS if s.key == key]} for key in GRIDS],
        "profiles": list(PROFILES)})


@api_view(["GET", "POST"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def runs(request):
    if request.method == "POST":
        try:
            kind, strategy, config = _clean(request.data)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=400)
        run = BacktestRun.objects.create(user=request.user, kind=kind, strategy=strategy, config=config)
        try:
            run_backtest_task.apply_async(kwargs={"run_id": run.id}, retry=False)
        except Exception:
            logger.exception("Could not queue backtest %s", run.id)
            run.delete()
            return Response({"detail": "The background worker is not reachable. Start Redis with 'docker compose "
                                       "up -d' and a worker for the backtests queue."}, status=503)
        return Response(_summary(run), status=202)

    mine = BacktestRun.objects.filter(user=request.user)
    return Response({"runs": [_summary(r) for r in mine[:20]], "attempts": mine.count()})


@api_view(["GET"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def detail(request, pk):
    run = BacktestRun.objects.filter(pk=pk, user=request.user).first()
    if run is None:
        return Response({"detail": "Backtest not found."}, status=404)
    return Response({**_summary(run), "config": run.config, "results": run.results})