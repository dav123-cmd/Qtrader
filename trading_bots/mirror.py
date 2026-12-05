import logging

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)
MIRROR_PHRASE = "ENABLE ALPACA MIRROR"


def us_session_likely_open(now=None):
    """True during the regular NYSE session, from your market calendar (holidays and early closes included)."""
    from market_data.sessions import us_equity_status

    return us_equity_status(now or timezone.now())["state"] == "open"

def fit_quantity(intent):
    """Scale an internal order down to the Alpaca caps. Returns 0 when even one share does not fit."""
    cfg = settings.BROKERS
    risk_per_share = intent.entry_hint - intent.stop
    if intent.entry_hint <= 0 or risk_per_share <= 0:
        return 0
    return max(0, min(int(intent.qty), cfg["MAX_QTY"], int(cfg["MAX_NOTIONAL_USD"] // intent.entry_hint),
                      int(cfg["MAX_RISK_USD"] // risk_per_share)))


def mirror_position(user, position, now=None):
    """Mirror one automatic paper order to Alpaca paper. Returns (outcome, reason). Never raises."""
    from trade_execution import bridge, service as exec_service
    from trade_execution.alpaca import BrokerError
    from trade_execution.service import ExecutionError, GateRejected

    from .models import BotRules

    row = BotRules.objects.filter(user=user).select_related("mirror_connection").first()
    if not row or not row.mirror_alpaca:
        return "off", ""
    try:
        conn = row.mirror_connection
        if conn is None or conn.user_id != user.id or not conn.enabled:
            return "mirror_skipped", "no usable Alpaca connection is selected"
        if str(getattr(position.instrument, "market", "")).lower() not in ("stocks", "stock"):
            return "mirror_skipped", "only stock orders can be mirrored to Alpaca"
        if not us_session_likely_open(now):
            return "mirror_skipped", "the US market is likely closed"
        intent = bridge.intent_from_paper_position(position)
        intent.qty = fit_quantity(intent)
        intent.source = "bot_mirror"
        if intent.qty < 1:
            return "mirror_skipped", "too small for the Alpaca caps (not even one share fits)"
        order = exec_service.submit_order(user, conn, intent, confirm=True)
    except GateRejected as exc:
        return "mirror_skipped", "; ".join(exc.reasons)
    except (ExecutionError, BrokerError) as exc:
        return "mirror_failed", str(exc)
    except Exception:
        logger.exception("Unexpected error while mirroring position %s", getattr(position, "pk", None))
        return "mirror_failed", "unexpected error (see the server log)"
    if order.status in ("rejected", "error"):
        return "mirror_failed", order.error or order.status
    return "mirror_sent", f"{order.symbol} x{order.qty} -> {order.status}"


def mirror_state(user):
    from trade_execution.models import BrokerConnection, BrokerOrder

    from .models import BotRules

    row = BotRules.objects.filter(user=user).select_related("mirror_connection").first()
    cfg = settings.BROKERS
    conn = row.mirror_connection if row else None
    eligible = BrokerConnection.objects.filter(user=user, enabled=True, mode=BrokerConnection.MODE_PAPER)
    orders = BrokerOrder.objects.filter(connection__user=user, source="bot_mirror")[:10]
    return {
        "enabled": bool(row and row.mirror_alpaca),
        "connection": {"id": conn.pk, "label": conn.label, "mode": conn.mode} if conn else None,
        "eligible_connections": [{"id": c.pk, "label": c.label} for c in eligible],
        "orders_switch": cfg["ORDERS_ENABLED"],
        "enable_phrase": MIRROR_PHRASE,
        "caps": {"max_qty": cfg["MAX_QTY"], "max_notional_usd": cfg["MAX_NOTIONAL_USD"],
                 "max_risk_usd": cfg["MAX_RISK_USD"], "max_orders_per_day": cfg["MAX_ORDERS_PER_DAY"]},
        "recent_orders": [{"symbol": o.symbol, "qty": o.qty, "status": o.status,
                           "filled_avg_price": o.filled_avg_price, "slippage_pct": o.slippage_pct,
                           "error": o.error, "created_at": o.created_at.isoformat()} for o in orders],
    }