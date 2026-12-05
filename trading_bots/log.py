import logging

logger = logging.getLogger(__name__)


def record(run, result, outcome, reason=""):
    """Write one decision row. A logging problem must never block trading, so errors are swallowed."""
    from .models import BotDecisionLog

    try:
        BotDecisionLog.objects.create(
            user=run.user, scan_run_id=run.pk, symbol=result.instrument.symbol, action=result.action,
            evidence_score=result.evidence_score, outcome=outcome, reason=str(reason)[:300])
    except Exception:
        logger.exception("Could not record the bot decision for scan %s", getattr(run, "pk", None))