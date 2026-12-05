import logging
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from accounts import two_factor, vault
from accounts.audit import audit

from .alpaca import AlpacaPaperClient, BrokerError, BrokerTimeout
from .gates import check_gates
from .models import BrokerConnection, BrokerOrder

logger = logging.getLogger(__name__)
NOT_REFRESHED = ["canceled", "expired", "rejected", "replaced", "not_found", "error"]


class ExecutionError(Exception):
    pass


class GateRejected(ExecutionError):
    def __init__(self, reasons):
        super().__init__("; ".join(reasons))
        self.reasons = reasons


def build_client(key_id, secret_key):
    return AlpacaPaperClient(key_id, secret_key)


def client_for(conn):
    key = vault.get_secret(conn.user, conn.key_secret_name)
    secret = vault.get_secret(conn.user, conn.secret_secret_name)
    if not key or not secret:
        raise ExecutionError("Stored credentials are missing. Remove and re-add the connection.")
    return build_client(key, secret)


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def summarize_account(a):
    return {
        "status": a.get("status"),
        "equity": _num(a.get("equity")),
        "cash": _num(a.get("cash")),
        "buying_power": _num(a.get("buying_power")),
        "currency": a.get("currency", "USD"),
        "trading_blocked": bool(a.get("trading_blocked")),
        "account_blocked": bool(a.get("account_blocked")),
        "last_equity": _num(a.get("last_equity")),
        "pattern_day_trader": bool(a.get("pattern_day_trader")),
    }


def create_connection(user, label, key_id, secret_key):
    label, key_id, secret_key = (label or "").strip(), (key_id or "").strip(), (secret_key or "").strip()
    if not (1 <= len(label) <= 60) or not key_id or not secret_key:
        raise ExecutionError("Label, key id and secret key are all required.")
    try:
        account = build_client(key_id, secret_key).account()  # nothing is stored if this fails
    except BrokerError as exc:
        raise ExecutionError(f"The broker did not accept these credentials: {exc}") from exc
    with transaction.atomic():
        conn = BrokerConnection.objects.create(user=user, label=label)
        vault.save_secret(user, conn.key_secret_name, key_id)
        vault.save_secret(user, conn.secret_secret_name, secret_key)
        conn.account = summarize_account(account)
        conn.last_synced = timezone.now()
        conn.save()
    audit(user, "broker_connected", f"{conn.label} (read-only)")
    return conn


def remove_connection(user, conn):
    vault.delete_secret(user, conn.key_secret_name)
    vault.delete_secret(user, conn.secret_secret_name)
    label = conn.label
    conn.delete()
    audit(user, "broker_removed", label)


def set_mode(user, conn, mode, code="", phrase=""):
    cfg = settings.BROKERS
    if mode == BrokerConnection.MODE_READ_ONLY:
        conn.mode = mode
        conn.save(update_fields=["mode"])
        audit(user, "broker_mode", f"{conn.label}: read_only")
        return conn
    if mode != BrokerConnection.MODE_PAPER:
        raise ExecutionError("Unknown mode.")
    if not cfg["ORDERS_ENABLED"]:
        raise ExecutionError("Paper orders are switched off on the server (BROKER_ORDERS_ENABLED).")
    if phrase != cfg["ENABLE_PHRASE"]:
        raise ExecutionError(f"Type the phrase exactly: {cfg['ENABLE_PHRASE']}")
    if not two_factor.is_enabled(user):
        raise ExecutionError("Turn on two-factor authentication before enabling orders.")
    try:
        method = two_factor.verify_login_code(user, code)
    except two_factor.TwoFactorLocked as exc:
        raise ExecutionError(str(exc)) from exc
    if method is None:
        raise ExecutionError("That authenticator code is not correct.")
    conn.mode = mode
    conn.save(update_fields=["mode"])
    audit(user, "broker_mode", f"{conn.label}: paper_orders")
    return conn


def _to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _trim(data):
    keep = {k: data.get(k) for k in ("id", "status", "qty", "filled_qty", "filled_avg_price",
                                     "submitted_at", "filled_at", "order_class")}
    keep["legs"] = [
        {k: leg.get(k) for k in ("id", "type", "order_type", "status", "limit_price", "stop_price",
                                 "filled_avg_price")}
        for leg in (data.get("legs") or []) if isinstance(leg, dict)
    ]
    return keep


def apply_order_data(order, data):
    order.broker_order_id = data.get("id") or order.broker_order_id
    order.status = str(data.get("status") or order.status)[:24]
    order.filled_qty = _to_float(data.get("filled_qty")) or 0.0
    avg = _to_float(data.get("filled_avg_price"))
    order.filled_avg_price = avg
    order.slippage_pct = (round((avg - order.entry_hint) / order.entry_hint * 100, 4)
                          if avg and order.entry_hint else None)
    order.raw = _trim(data)


def submit_order(user, conn, intent, confirm=False):
    if confirm is not True:
        raise ExecutionError("Confirmation is required to send an order.")
    reasons = check_gates(conn, intent)
    if reasons:
        audit(user, "broker_order_blocked", f"{intent.symbol}: {'; '.join(reasons)}"[:480])
        raise GateRejected(reasons)
    client = client_for(conn)
    try:
        snapshot = summarize_account(client.account())
        snapshot["position_count"] = (conn.account or {}).get("position_count")
    except BrokerError as exc:
        raise ExecutionError(f"Could not read the broker account: {exc}") from exc
    conn.account = snapshot
    conn.save(update_fields=["account"])
    if snapshot["trading_blocked"] or snapshot["account_blocked"]:
        raise GateRejected(["The broker account is blocked from trading."])
    needed = intent.qty * intent.entry_hint
    if snapshot["buying_power"] is not None and snapshot["buying_power"] < needed:
        raise GateRejected(["Not enough buying power for this order."])

    order = BrokerOrder.objects.create(
        connection=conn, client_order_id="qtx-" + uuid.uuid4().hex[:24], symbol=intent.symbol,
        side=intent.side, qty=intent.qty, entry_hint=intent.entry_hint, stop_price=intent.stop,
        target_price=intent.target, source=intent.source, paper_position_id=intent.paper_position_id,
    )
    try:
        data = client.submit_bracket(intent, order.client_order_id)
    except BrokerTimeout:
        order.status, order.error = "unknown", "No answer from the broker. Sync will resolve the outcome."
    except BrokerError as exc:
        definite = exc.status is not None and exc.status < 500
        order.status = "rejected" if definite else "unknown"
        order.error = str(exc)[:300]
    else:
        apply_order_data(order, data)
    order.save()
    audit(user, "broker_order", f"{order.symbol} x{order.qty} -> {order.status}")
    return order


def cancel_open(user, conn):
    client = client_for(conn)
    try:
        client.cancel_all()
    except BrokerError as exc:
        raise ExecutionError(f"Broker error: {exc}") from exc
    audit(user, "broker_cancel_open", conn.label)
    return sync_connection(conn)


def sync_connection(conn):
    try:
        client = client_for(conn)
        account = client.account()
        positions = client.positions()
        broker_orders = client.orders(status="all", limit=100)
    except (BrokerError, ExecutionError) as exc:
        conn.last_error = str(exc)[:300]
        conn.save(update_fields=["last_error"])
        return {"ok": False, "error": conn.last_error}

    by_cid = {o.get("client_order_id"): o for o in broker_orders if isinstance(o, dict)}
    updated = 0
    for order in conn.orders.exclude(status__in=NOT_REFRESHED):
        data = by_cid.get(order.client_order_id)
        if data is not None:
            apply_order_data(order, data)
            order.save()
            updated += 1
        elif order.status in ("unknown", "pending_submit") and \
                timezone.now() - order.created_at > timedelta(minutes=10):
            order.status = "not_found"
            order.error = "The broker has no record of this order."
            order.save()
            updated += 1

    ours = set(conn.orders.filter(status__in=["filled", "partially_filled"]).values_list("symbol", flat=True))
    conn.drift = [{"symbol": p.get("symbol"), "qty": _to_float(p.get("qty"))}
                  for p in positions if isinstance(p, dict) and p.get("symbol") not in ours]
    conn.account = summarize_account(account)
    conn.account["position_count"] = len(positions)
    conn.last_synced = timezone.now()
    conn.last_error = ""
    conn.save()
    return {"ok": True, "orders_updated": updated, "positions": len(positions), "drift": conn.drift}


def sync_all():
    results = {}
    for conn in BrokerConnection.objects.filter(enabled=True):
        try:
            results[conn.pk] = sync_connection(conn)
        except Exception:
            logger.exception("Broker sync failed for connection %s", conn.pk)
            results[conn.pk] = {"ok": False, "error": "unexpected error"}
    return results