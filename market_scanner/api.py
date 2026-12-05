import logging
from datetime import timedelta
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.throttling import UserRateThrottle
from accounts.throttles import HeavyThrottle 
from django.conf import settings
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import ScanResult, ScanRun
from .tasks import run_scan_task

logger = logging.getLogger(__name__)


def _run_dict(run):
    duration = (run.finished_at - run.started_at).total_seconds() if run.finished_at else None
    return {
        "id": run.id, "trigger": run.trigger, "status": run.status, "trade_timeframe": run.trade_timeframe,
        "started_at": run.started_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "duration_s": duration, "error": run.error,
        "counts": {"total": run.instruments_total, "screened": run.screened, "analysed": run.analysed,
                   "skipped": run.skipped, "errors": run.errors},
    }


def _result_dict(result):
    payload = result.decision.payload if result.decision else {}
    return {
        "id": result.id, "rank": result.rank, "symbol": result.instrument.symbol,
        "name": result.instrument.name, "market": result.instrument.market, "status": result.status,
        "prescreen_score": result.prescreen_score, "bias": result.bias or None, "tags": result.tags,
        "action": result.action or None, "evidence_score": result.evidence_score,
        "decision_id": result.decision_id,
        "headline": (payload.get("report") or {}).get("headline"),
        "explanation": payload.get("explanation"),
        "trade_plan": payload.get("trade_plan"),
        "detail": result.detail,
    }


@api_view(["GET"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def latest(request):
    run = ScanRun.objects.first()
    if run is None:
        return Response({"run": None, "results": [], "skipped": []})
    rows = run.results.select_related("instrument", "decision")
    return Response({
        "run": _run_dict(run),
        "results": [_result_dict(r) for r in rows.exclude(status=ScanResult.Status.SKIPPED)
                    .order_by("rank", "-prescreen_score")],
        "skipped": [{"symbol": r.instrument.symbol, "market": r.instrument.market, "detail": r.detail}
                    for r in rows.filter(status=ScanResult.Status.SKIPPED)],
    })


@api_view(["GET"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def runs(request):
    return Response({"runs": [_run_dict(r) for r in ScanRun.objects.all()[:10]]})


@api_view(["POST"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def run(request):
    minutes = getattr(settings, "SCANNER", {}).get("STALE_RUN_MINUTES", 30)
    recent = timezone.now() - timedelta(minutes=minutes)
    if ScanRun.objects.filter(status=ScanRun.Status.RUNNING, started_at__gte=recent).exists():
        return Response({"detail": "A scan is already running."}, status=409)
    try:
        run_scan_task.apply_async(kwargs={"trigger": "manual", "user_id": request.user.id}, retry=False)
    except Exception:
        logger.exception("Could not queue a scan")
        return Response({"detail": "The background worker is not reachable. Start Redis with "
                                   "'docker compose up -d' and the Celery worker, then try again."}, status=503)
    return Response({"detail": "Scan queued."}, status=202)

from .models import SignalOutcome
from .signals import forward_stats


@api_view(["GET"])
@throttle_classes([UserRateThrottle, HeavyThrottle])
def signals(request):
    now = timezone.now()
    rows = []
    for o in SignalOutcome.objects.select_related("decision__instrument")[:50]:
        d = o.decision
        rows.append({
            "id": o.id, "decision_id": d.id, "symbol": d.instrument.symbol, "action": d.action,
            "trade_timeframe": d.trade_timeframe, "evidence_score": d.evidence_score,
            "plan": d.payload.get("trade_plan"), "created_at": d.created_at.isoformat(),
            "age_hours": round((now - d.created_at).total_seconds() / 3600, 1),
            "status": o.status, "r_multiple": o.r_multiple, "candles_checked": o.candles_checked,
            "resolved_at": o.resolved_at.isoformat() if o.resolved_at else None, "detail": o.detail,
        })
    return Response({"stats": forward_stats(), "signals": rows})