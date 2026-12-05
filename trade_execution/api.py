from django.conf import settings
from django.utils import timezone
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from accounts.throttles import SensitiveThrottle

from . import bridge, service
from .alpaca import BrokerError
from .gates import OrderIntent
from .models import BrokerConnection, BrokerOrder

SENS = [UserRateThrottle, SensitiveThrottle]


def _flags():
    cfg = settings.BROKERS
    return {"orders_enabled": cfg["ORDERS_ENABLED"], "max_notional_usd": cfg["MAX_NOTIONAL_USD"],
            "max_risk_usd": cfg["MAX_RISK_USD"], "max_qty": cfg["MAX_QTY"],
            "max_orders_per_day": cfg["MAX_ORDERS_PER_DAY"], "enable_phrase": cfg["ENABLE_PHRASE"]}


def _conn_json(c):
    return {"id": c.pk, "broker": c.broker, "label": c.label, "mode": c.mode, "enabled": c.enabled,
            "account": c.account, "last_synced": c.last_synced.isoformat() if c.last_synced else None,
            "last_error": c.last_error, "drift": c.drift}


def _order_json(o):
    return {"id": o.pk, "connection": o.connection_id, "client_order_id": o.client_order_id,
            "symbol": o.symbol, "side": o.side, "qty": o.qty, "entry_hint": o.entry_hint,
            "stop": o.stop_price, "target": o.target_price, "status": o.status,
            "filled_qty": o.filled_qty, "filled_avg_price": o.filled_avg_price,
            "slippage_pct": o.slippage_pct, "source": o.source, "error": o.error,
            "legs": (o.raw or {}).get("legs", []), "created_at": o.created_at.isoformat()}


def _fail(exc):
    if isinstance(exc, service.GateRejected):
        return Response({"detail": "Order blocked by safety gates.", "reasons": exc.reasons}, status=400)
    if isinstance(exc, service.ExecutionError):
        return Response({"detail": str(exc)}, status=400)
    if isinstance(exc, BrokerError):
        return Response({"detail": f"Broker error: {exc}"}, status=502)
    raise exc


def _conn(request, pk):
    return BrokerConnection.objects.filter(pk=pk, user=request.user).first()


def _missing():
    return Response({"detail": "Connection not found."}, status=404)


@api_view(["GET", "POST"])
@throttle_classes(SENS)
def connections(request):
    if request.method == "POST":
        try:
            conn = service.create_connection(request.user, request.data.get("label"),
                                             request.data.get("key_id"), request.data.get("secret_key"))
        except (service.ExecutionError, BrokerError) as exc:
            return _fail(exc)
        return Response(_conn_json(conn), status=201)
    rows = BrokerConnection.objects.filter(user=request.user)
    return Response({"flags": _flags(), "results": [_conn_json(c) for c in rows]})


@api_view(["DELETE"])
@throttle_classes(SENS)
def connection_detail(request, pk):
    conn = _conn(request, pk)
    if conn is None:
        return _missing()
    service.remove_connection(request.user, conn)
    return Response({"deleted": pk})


@api_view(["POST"])
@throttle_classes(SENS)
def connection_sync(request, pk):
    conn = _conn(request, pk)
    if conn is None:
        return _missing()
    result = service.sync_connection(conn)
    conn.refresh_from_db()
    return Response({"result": result, "connection": _conn_json(conn)})


@api_view(["POST"])
@throttle_classes(SENS)
def connection_mode(request, pk):
    conn = _conn(request, pk)
    if conn is None:
        return _missing()
    try:
        service.set_mode(request.user, conn, request.data.get("mode"), request.data.get("code", ""),
                         request.data.get("phrase", ""))
    except service.ExecutionError as exc:
        return _fail(exc)
    return Response(_conn_json(conn))


@api_view(["GET"])
def connection_snapshot(request, pk):
    conn = _conn(request, pk)
    if conn is None:
        return _missing()
    try:
        client = service.client_for(conn)
        account = service.summarize_account(client.account())
        positions = client.positions()
        orders = client.orders(limit=20)
    except (service.ExecutionError, BrokerError) as exc:
        return _fail(exc)
    return Response({
        "account": account,
        "positions": [{k: p.get(k) for k in ("symbol", "qty", "avg_entry_price", "current_price", "unrealized_pl")}
                      for p in positions if isinstance(p, dict)],
        "orders": [{k: o.get(k) for k in ("id", "client_order_id", "symbol", "side", "qty", "status",
                                          "type", "filled_avg_price")}
                   for o in orders if isinstance(o, dict)],
    })


def _ticket_intent(ticket):
    try:
        return OrderIntent(
            symbol=str(ticket.get("symbol", "")).strip().upper(), side="buy",
            qty=int(str(ticket.get("qty", "")).strip()), entry_hint=float(ticket.get("entry")),
            stop=float(ticket.get("stop")), target=float(ticket.get("target")),
            source="ticket", created_at=timezone.now(),
        )
    except (TypeError, ValueError):
        raise service.ExecutionError("Ticket fields must be numbers (quantity a whole number).")


@api_view(["POST"])
@throttle_classes(SENS)
def submit(request, pk):
    conn = _conn(request, pk)
    if conn is None:
        return _missing()
    body = request.data
    try:
        if body.get("paper_position_id"):
            position = bridge.load_paper_position(request.user, body["paper_position_id"])
            if position is None:
                return Response({"detail": "Paper position not found."}, status=404)
            intent = bridge.intent_from_paper_position(position, body.get("qty"))
        else:
            intent = _ticket_intent(body.get("ticket") or {})
        order = service.submit_order(request.user, conn, intent, confirm=body.get("confirm") is True)
    except service.ExecutionError as exc:
        return _fail(exc)
    return Response(_order_json(order), status=201)


@api_view(["POST"])
@throttle_classes(SENS)
def cancel_open(request, pk):
    conn = _conn(request, pk)
    if conn is None:
        return _missing()
    try:
        result = service.cancel_open(request.user, conn)
    except service.ExecutionError as exc:
        return _fail(exc)
    return Response({"result": result})


@api_view(["GET"])
def orders_log(request):
    qs = BrokerOrder.objects.filter(connection__user=request.user)
    if request.query_params.get("connection"):
        qs = qs.filter(connection_id=request.query_params["connection"])
    return Response({"results": [_order_json(o) for o in qs[:100]]})