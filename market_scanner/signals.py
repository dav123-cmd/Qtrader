import logging
from datetime import datetime, timedelta

from django.conf import settings
from django.utils import timezone

from market_data.services import MarketDataService
from notifications.service import notify

from .models import ScanResult, SignalOutcome

logger = logging.getLogger(__name__)
RESOLVED = ("target_hit", "stop_hit", "expired")


def register_signals(run):
    """Every analysed BUY or SELL with a complete trade plan becomes a tracked signal."""
    created = []
    for result in run.results.filter(status=ScanResult.Status.ANALYSED, action__in=("BUY", "SELL")) \
            .select_related("decision"):
        payload = result.decision.payload if result.decision else {}
        if not payload.get("trade_plan") or not (payload.get("data") or {}).get("last_candle"):
            continue
        outcome, was_created = SignalOutcome.objects.get_or_create(decision=result.decision)
        if was_created:
            created.append(outcome)
    return created


def evaluate_signal(action, plan, candles, horizon):
    """candles: those after the signal candle, oldest first. Both barriers in one candle counts as a stop."""
    side = 1 if action == "BUY" else -1
    entry, stop, target = plan["entry"], plan["stop_loss"], plan["take_profit"]
    risk = abs(entry - stop)
    checked = 0
    for candle in candles[:horizon]:
        checked += 1
        stop_hit = candle.low <= stop if side == 1 else candle.high >= stop
        target_hit = candle.high >= target if side == 1 else candle.low <= target
        if stop_hit:
            return {"status": "stop_hit", "r": -1.0, "exit": stop, "at": candle.timestamp, "checked": checked}
        if target_hit:
            return {"status": "target_hit", "r": float(plan["risk_reward"]), "exit": target,
                    "at": candle.timestamp, "checked": checked}
    if len(candles) >= horizon:
        last = candles[horizon - 1]
        r = max(-1.0, min(float(plan["risk_reward"]), side * (last.close - entry) / risk))
        return {"status": "expired", "r": r, "exit": last.close, "at": last.timestamp, "checked": horizon}
    return {"status": "open", "checked": checked}


def _default_candles(instrument):
    return MarketDataService().get_candles(instrument, "1h", limit=300, use_cache=False).candles


def _notify_outcome(outcome):
    decision = outcome.decision
    symbol, side = decision.instrument.symbol, "long" if decision.action == "BUY" else "short"
    title = {"target_hit": f"Take-profit reached: {symbol} {side} signal ({outcome.r_multiple:+.1f}R)",
             "stop_hit": f"Stop-loss hit: {symbol} {side} signal ({outcome.r_multiple:+.1f}R)",
             "expired": f"Signal expired: {symbol} {side} ({outcome.r_multiple:+.1f}R)"}[outcome.status]
    body = (f"The {decision.action} signal from {decision.created_at:%Y-%m-%d %H:%M} UTC resolved after "
            f"{outcome.candles_checked} candles at {outcome.exit_price}, a result of {outcome.r_multiple:+.2f}R. "
            "This tracks the signal, not a position, and assumes a fill at the planned entry.")
    notify(decision.user, "signal_outcome", title, body,
           {"symbol": symbol, "decision_id": decision.id, "status": outcome.status, "link": "/signals/"},
           severity="warning" if outcome.status == "stop_hit" else "info",
           dedupe_key=f"outcome:{decision.id}")


def track_signals(candle_source=None, now=None):
    """Check every open signal against later candles. Returns the outcomes that resolved."""
    source = candle_source or _default_candles
    horizon = getattr(settings, "SIGNALS", {}).get("HORIZON_CANDLES", 24)
    fetched, resolved = {}, []

    for outcome in SignalOutcome.objects.filter(status=SignalOutcome.Status.OPEN) \
            .select_related("decision__instrument", "decision__user"):
        decision = outcome.decision
        plan = decision.payload.get("trade_plan")
        last_candle = (decision.payload.get("data") or {}).get("last_candle")
        outcome.last_checked_at = now or timezone.now()
        if not plan or not last_candle:
            outcome.status, outcome.detail = SignalOutcome.Status.UNRESOLVABLE, "The decision has no trade plan."
            outcome.save()
            continue

        symbol = decision.instrument.symbol
        if symbol not in fetched:
            try:
                fetched[symbol] = source(decision.instrument)
            except Exception:  # provider trouble: leave the signal open and try again next hour
                logger.warning("Could not fetch candles for %s while tracking signals", symbol, exc_info=True)
                fetched[symbol] = None
        candles = fetched[symbol]
        if candles is None:
            outcome.save(update_fields=["last_checked_at"])
            continue

        signal_candle = datetime.fromisoformat(last_candle)
        if not candles or candles[0].timestamp > signal_candle + timedelta(hours=1):
            outcome.status = SignalOutcome.Status.UNRESOLVABLE
            outcome.detail = "Not enough candle history to check this signal."
            outcome.save()
            continue

        later = [c for c in candles if c.timestamp > signal_candle]
        result = evaluate_signal(decision.action, plan, later, horizon)
        outcome.candles_checked = result["checked"]
        if result["status"] == "open":
            outcome.save(update_fields=["candles_checked", "last_checked_at"])
            continue
        outcome.status = result["status"]
        outcome.r_multiple, outcome.exit_price, outcome.resolved_at = result["r"], result["exit"], result["at"]
        outcome.save()
        _notify_outcome(outcome)
        resolved.append(outcome)
    return resolved


def forward_stats():
    outcomes = SignalOutcome.objects
    rs = list(outcomes.filter(status__in=RESOLVED).values_list("r_multiple", flat=True))
    n = len(rs)
    hits = outcomes.filter(status="target_hit").count()
    return {
        "resolved": n,
        "open": outcomes.filter(status="open").count(),
        "unresolvable": outcomes.filter(status="unresolvable").count(),
        "target_hits": hits,
        "stop_hits": outcomes.filter(status="stop_hit").count(),
        "expired": outcomes.filter(status="expired").count(),
        "hit_rate": hits / n if n else None,
        "mean_r": sum(rs) / n if n else None,
        "total_r": sum(rs) if n else 0.0,
        "note": ("A running record of the system's own signals. Judge it only after 100 or more resolved "
                 "signals; signals from different markets in the same hours are correlated."),
    }