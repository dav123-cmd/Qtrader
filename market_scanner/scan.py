import logging
import time
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone
from notifications.rules import alert_scan_failed, generate_scan_alerts
from paper_trading.service import propose_from_scan
from .signals import register_signals
from central_intelligence.market_modules import get_module
from central_intelligence.models import Decision
from central_intelligence.orchestrator import CentralIntelligence
from market_data.models import Instrument
from market_data.services import MarketDataService
from technical_analysis.frames import candles_to_frame

from .models import ScanResult, ScanRun
from .prescreen import prescreen_frame

logger = logging.getLogger(__name__)
MIN_CANDLES = 250
TIER = {"BUY": 0, "SELL": 0, "HOLD": 1, "NO TRADE": 2}


class ScanAlreadyRunning(RuntimeError):
    pass


class SkipInstrument(Exception):
    """Raised when an instrument should not be scanned right now. The message says why."""


def default_screener(instrument, now):
    """Stage 1 for one instrument. Cheap checks first, so closed markets cost no data requests."""
    module = get_module(instrument.market)
    if module:
        view = module.assess(instrument, now)
        if view["blockers"]:
            raise SkipInstrument(view["blockers"][0])
    if settings.MARKET_DATA["PROVIDERS"].get(instrument.market) in (None, "mock"):
        raise SkipInstrument("sample data (the mock provider is configured for this market)")

    result = MarketDataService().get_candles(instrument, "1h", limit=300)
    if result.data_type == "sample":
        raise SkipInstrument("sample data")
    frame = candles_to_frame(result.candles)
    if len(frame) < MIN_CANDLES:
        raise SkipInstrument(f"only {len(frame)} candles available")
    closed_at = frame.index[-1].to_pydatetime() + timedelta(hours=1)
    if (now - closed_at).total_seconds() > 3 * 3600:
        raise SkipInstrument("the latest candle is stale")

    screened = prescreen_frame(frame)
    screened["source"] = result.source
    return screened


def default_analyser(instrument, timeframe, user):
    return CentralIntelligence().analyze(instrument, timeframe, user=user)


def _screen_all(run, instruments, screener, now, pause):
    results = []
    for instrument in instruments:
        result = ScanResult(run=run, instrument=instrument)
        fetched = True
        try:
            data = screener(instrument, now)
        except SkipInstrument as exc:
            result.status, result.detail = ScanResult.Status.SKIPPED, str(exc)[:300]
            fetched = False
        except Exception as exc:  # one broken instrument must not stop the scan
            logger.exception("Pre-screen failed for %s", instrument.symbol)
            result.status, result.detail = ScanResult.Status.ERROR, f"{type(exc).__name__}: {exc}"[:300]
        else:
            result.status = ScanResult.Status.SCREENED
            result.prescreen_score = data["score"]
            result.bias = data["bias"] or ""
            result.tags = data["tags"]
            result.prescreen = data
        result.save()
        results.append(result)
        if fetched and pause:
            time.sleep(pause)
    return results


def _analyse_top(results, analyser, timeframe, owner, top_n, min_score):
    candidates = sorted(
        (r for r in results if r.status == ScanResult.Status.SCREENED and r.prescreen_score >= min_score),
        key=lambda r: -r.prescreen_score)[:top_n]
    for result in candidates:
        try:
            decision = analyser(result.instrument, timeframe, owner)
        except Exception as exc:  # isolate failures
            logger.exception("Full analysis failed for %s", result.instrument.symbol)
            result.status = ScanResult.Status.ERROR
            result.detail = f"{type(exc).__name__}: {exc}"[:300]
            result.save()
            continue
        result.decision = Decision.objects.filter(pk=decision.get("id")).first()
        result.action = decision["action"]
        result.evidence_score = decision["evidence"]["score"]
        result.status = ScanResult.Status.ANALYSED
        result.save()


def _rank(results):
    def key(r):
        if r.status == ScanResult.Status.ANALYSED:
            return (TIER.get(r.action, 2), -(r.evidence_score or 0), -(r.prescreen_score or 0))
        return (3, 0, -(r.prescreen_score or 0))

    ranked = sorted((r for r in results if r.status in (ScanResult.Status.ANALYSED, ScanResult.Status.SCREENED)),
                    key=key)
    for position, result in enumerate(ranked, start=1):
        result.rank = position
        result.save(update_fields=["rank"])



def _after_scan(run):
    """Register signals, raise alerts and propose paper orders. Each step is isolated."""
    for step in (register_signals, generate_scan_alerts, propose_from_scan):
        try:
            step(run)
        except Exception:
            logger.exception("Post-scan step %s failed for scan %s", getattr(step, "__name__", step), run.id)



def run_scan(user=None, trigger="manual", top_n=None, markets=None, now=None,
             screener=None, analyser=None, sleep=None):
    config = getattr(settings, "SCANNER", {})
    top_n = config.get("TOP_N", 5) if top_n is None else top_n
    min_score = config.get("MIN_PRESCREEN", 0.45)
    timeframe = config.get("TRADE_TIMEFRAME", "1h")
    pause = config.get("SLEEP_SECONDS", 0.5) if sleep is None else sleep
    screener, analyser = screener or default_screener, analyser or default_analyser
    now = now or timezone.now()

    cutoff = timezone.now() - timedelta(minutes=config.get("STALE_RUN_MINUTES", 30))
    ScanRun.objects.filter(status=ScanRun.Status.RUNNING, started_at__lt=cutoff).update(
        status=ScanRun.Status.FAILED, error="Timed out; the worker probably stopped.", finished_at=timezone.now())
    if ScanRun.objects.filter(status=ScanRun.Status.RUNNING).exists():
        raise ScanAlreadyRunning("A scan is already running.")

    owner = user or get_user_model().objects.filter(is_superuser=True).order_by("id").first()
    instruments = Instrument.objects.filter(is_active=True)
    if markets:
        instruments = instruments.filter(market__in=markets)
    instruments = list(instruments)

    run = ScanRun.objects.create(user=owner, trigger=trigger, trade_timeframe=timeframe,
                                 instruments_total=len(instruments),
                                 params={"top_n": top_n, "min_prescreen": min_score})
    try:
        results = _screen_all(run, instruments, screener, now, pause)
        _analyse_top(results, analyser, timeframe, owner, top_n, min_score)
        _rank(results)
    except Exception as exc:
        logger.exception("Scan %s failed", run.id)
        run.status, run.error, run.finished_at = ScanRun.Status.FAILED, str(exc)[:300], timezone.now()
        run.save()
        try:
            alert_scan_failed(run)
        except Exception:
            logger.exception("Could not send the scan-failed alert")
        
        raise

    statuses = [r.status for r in results]
    run.status = ScanRun.Status.COMPLETED
    run.finished_at = timezone.now()
    run.analysed = statuses.count(ScanResult.Status.ANALYSED)
    run.screened = run.analysed + statuses.count(ScanResult.Status.SCREENED)
    run.skipped = statuses.count(ScanResult.Status.SKIPPED)
    run.errors = statuses.count(ScanResult.Status.ERROR)
    run.save()
    _after_scan(run)
    return run