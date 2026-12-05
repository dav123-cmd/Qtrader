from datetime import timedelta

from django.conf import settings
from django.db.models import Count
from django.utils import timezone

from dashboard import status as sys_status

ACTIVE = ("pending", "working", "open")


def next_scan_time(now):
    minutes = [5]
    try:
        schedule = settings.CELERY_BEAT_SCHEDULE["hourly-scan"]["schedule"]
        minutes = sorted(int(m) for m in schedule.minute) or [5]
    except Exception:
        pass  # fall back to the documented default: minute 5 of every hour
    for minute in minutes:
        candidate = now.replace(minute=minute, second=0, microsecond=0)
        if candidate > now:
            return candidate
    return (now + timedelta(hours=1)).replace(minute=minutes[0], second=0, microsecond=0)


def _iso(value):
    return value.isoformat() if value else None


def _scan_dict(run):
    if run is None:
        return None
    return {"id": run.pk, "trigger": run.trigger, "status": run.status, "started_at": _iso(run.started_at),
            "finished_at": _iso(run.finished_at), "instruments_total": run.instruments_total,
            "screened": run.screened, "analysed": run.analysed, "errors": run.errors, "error": run.error}


def pipeline_state(user, now=None):
    from market_scanner.models import ScanRun
    from paper_trading.models import PaperPosition, PaperSettings
    from risk_management.models import RiskAccount
    from .models import BotDecisionLog

    now = now or timezone.now()
    prefs = PaperSettings.objects.filter(user=user).first()
    automation_on = bool(prefs and prefs.automation_enabled)
    age = sys_status.heartbeat_age()
    alive = age is not None and age <= sys_status.HEARTBEAT_MAX_AGE
    upcoming = next_scan_time(now)

    runs = ScanRun.objects.filter(user=user)
    last = runs.order_by("-started_at", "-id").first()
    last_done = runs.filter(status="completed").exclude(finished_at=None).order_by("-finished_at").first()

    logs = BotDecisionLog.objects.filter(user=user)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    today = list(logs.filter(created_at__gte=midnight).values_list("outcome", flat=True))
    decided = [o for o in today if o in ("order_placed", "proposal_created", "skipped")]
    rows = logs.filter(scan_run_id=last_done.pk) if last_done else logs.none()
    active = dict(PaperPosition.objects.filter(user=user, source="scan", status__in=ACTIVE)
                  .values_list("status").annotate(n=Count("id")))

    warnings = []
    if automation_on and not alive:
        warnings.append("Automation is ON but no scheduler heartbeat was seen, so scans will not run on their own. "
                        "Start the Celery worker and beat (or the Docker stack), or run a scan from the Scanner page.")
    account = RiskAccount.objects.filter(user=user).first()
    if account and account.kill_switch:
        warnings.append("The kill switch is engaged. No new orders will be placed.")
    if automation_on and alive and last is None:
        warnings.append(f"No scan has run yet. The first scheduled scan is expected at {upcoming:%H:%M} UTC.")
    if automation_on and alive and last_done and now - last_done.finished_at > timedelta(hours=3):
        warnings.append("The last completed scan was more than 3 hours ago. Check the worker log.")

    return {
        "automation_on": automation_on,
        "scheduler": {"alive": alive, "heartbeat_age_seconds": round(age) if age is not None else None,
                      "schedule": f"every hour at minute {upcoming.minute:02d} UTC", "next_scan": upcoming.isoformat()},
        "last_scan": _scan_dict(last),
        "last_scan_decisions": [{"symbol": r.symbol, "action": r.action, "evidence_score": r.evidence_score,
                                 "outcome": r.outcome, "reason": r.reason} for r in rows],
        "today": {"candidates": len(decided), "orders": today.count("order_placed"),
                  "proposals": today.count("proposal_created"), "skipped": today.count("skipped"),
                  "mirrored": today.count("mirror_sent"),
                  "mirror_issues": today.count("mirror_skipped") + today.count("mirror_failed")},
        "active_positions": active,
        "warnings": warnings,
    }