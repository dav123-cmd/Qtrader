from celery import shared_task
from django.contrib.auth import get_user_model

from .scan import ScanAlreadyRunning, run_scan


@shared_task(name="market_scanner.run_scan")
def run_scan_task(trigger="scheduled", user_id=None, top_n=None):
    user = get_user_model().objects.filter(pk=user_id).first() if user_id else None
    try:
        run = run_scan(user=user, trigger=trigger, top_n=top_n)
    except ScanAlreadyRunning:
        return {"skipped": "a scan is already running"}
    return {"run_id": run.id, "status": run.status}

from .signals import track_signals


@shared_task(name="market_scanner.track_signals")
def track_signals_task():
    return {"resolved": len(track_signals())}