import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from django.conf import settings
from django.utils import timezone

SYMBOL_RE = re.compile(r"^[A-Z]{1,5}$")


@dataclass
class OrderIntent:
    symbol: str
    side: str
    qty: int
    entry_hint: float
    stop: float
    target: float
    source: str = "ticket"
    paper_position_id: Optional[int] = None
    created_at: Optional[datetime] = None


def kill_switch_engaged(user):
    from risk_management.models import RiskAccount
    account = RiskAccount.objects.filter(user=user).first()
    return bool(account and account.kill_switch)


def _positive(*values):
    return all(isinstance(v, (int, float)) and math.isfinite(v) and v > 0 for v in values)


def check_gates(conn, intent, now=None):
    """Return a list of human-readable failures. An empty list means every gate passed."""
    from .models import BrokerOrder
    cfg = settings.BROKERS
    now = now or timezone.now()
    fails = []

    if not cfg["ORDERS_ENABLED"]:
        fails.append("Broker orders are switched off (BROKER_ORDERS_ENABLED is not true).")
    if not conn.enabled:
        fails.append("This connection is disabled.")
    if conn.mode != conn.MODE_PAPER:
        fails.append("This connection is read-only. Enable paper orders first.")
    if kill_switch_engaged(conn.user):
        fails.append("The kill switch is engaged.")
    if intent.side != "buy":
        fails.append("Only long (buy) orders are supported.")
    if not SYMBOL_RE.match(str(intent.symbol or "")):
        fails.append("Symbol is not a valid US stock ticker.")

    qty_ok = isinstance(intent.qty, int) and 1 <= intent.qty <= cfg["MAX_QTY"]
    if not qty_ok:
        fails.append(f"Quantity must be a whole number from 1 to {cfg['MAX_QTY']}.")

    if _positive(intent.entry_hint, intent.stop, intent.target):
        if not (intent.stop < intent.entry_hint < intent.target):
            fails.append("Prices must satisfy stop < entry < target.")
        else:
            risk_per = intent.entry_hint - intent.stop
            reward = intent.target - intent.entry_hint
            if risk_per / intent.entry_hint * 100 > cfg["MAX_STOP_DISTANCE_PCT"]:
                fails.append(f"Stop distance is wider than {cfg['MAX_STOP_DISTANCE_PCT']}% of entry.")
            if reward / risk_per < cfg["MIN_RR"]:
                fails.append(f"Reward-to-risk is below {cfg['MIN_RR']}.")
            if qty_ok:
                if intent.qty * intent.entry_hint > cfg["MAX_NOTIONAL_USD"]:
                    fails.append(f"Order value exceeds the ${cfg['MAX_NOTIONAL_USD']:.0f} cap.")
                if intent.qty * risk_per > cfg["MAX_RISK_USD"]:
                    fails.append(f"Risk at the stop exceeds the ${cfg['MAX_RISK_USD']:.0f} cap.")
    else:
        fails.append("Prices must be positive numbers.")

    max_age = timedelta(minutes=cfg["INTENT_MAX_AGE_MINUTES"])
    if intent.created_at is not None and now - intent.created_at > max_age:
        fails.append(f"The plan is older than {cfg['INTENT_MAX_AGE_MINUTES']} minutes.")

    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    today = (BrokerOrder.objects.filter(connection__user=conn.user, created_at__gte=start)
             .exclude(status__in=["rejected", "not_found", "error"]).count())
    if today >= cfg["MAX_ORDERS_PER_DAY"]:
        fails.append(f"Daily order limit ({cfg['MAX_ORDERS_PER_DAY']}) reached.")

    if BrokerOrder.objects.filter(connection=conn, symbol=intent.symbol).exclude(
            status__in=BrokerOrder.TERMINAL).exists():
        fails.append(f"An order for {intent.symbol} is already open.")
    return fails