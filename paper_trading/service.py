import math
from datetime import datetime, timedelta

from django.conf import settings
from django.utils import timezone
from numpy import minimum

from accounts.models import AuditLog
from market_data.services import MarketDataService
from notifications.service import notify
from risk_management.exposure import PositionExposure
from risk_management.service import assess_decision, get_account, record_trade_result
from risk_management.sizing import LOT_SIZE
from trading_journal.service import record_closed_position

from .engine import close_metrics, simulate_position
from .models import PaperPosition, PaperSettings

ACTIVE = ("pending", "working", "open")


class PaperError(ValueError):
    pass


def _cfg():
    return getattr(settings, "PAPER", {})


def default_candles(instrument):
    return MarketDataService().get_candles(instrument, "1h", limit=300, use_cache=False).candles


def get_settings(user):
    return PaperSettings.objects.get_or_create(user=user)[0]


def set_automation(user, enabled, ip=None):
    prefs = get_settings(user)
    prefs.automation_enabled = bool(enabled)
    prefs.save()
    AuditLog.objects.create(user=user, action="paper_automation", ip_address=ip,
                            detail=f"Automation (Mode B) {'enabled' if enabled else 'disabled'}.")
    return prefs


def open_exposures(user):
    """What the risk engine counts as open exposure: orders waiting to fill and open positions."""
    rows = PaperPosition.objects.filter(user=user, status__in=("working", "open")).select_related("instrument")
    return [PositionExposure(p.instrument.symbol, p.instrument.market, p.side, p.planned_risk) for p in rows]


def position_dict(p):
    stamp = lambda value: value.isoformat() if value else None  # noqa: E731
    return {
        "id": p.id, "symbol": p.instrument.symbol, "name": p.instrument.name, "market": p.instrument.market,
        "side": p.side, "status": p.status, "source": p.source, "planned_entry": p.planned_entry,
        "stop_loss": p.stop_loss, "take_profit": p.take_profit, "units": p.units, "lots": p.lots,
        "planned_risk": round(p.planned_risk, 2), "evidence_score": p.evidence_score,
        "created_at": stamp(p.created_at), "pending_until": stamp(p.pending_until),
        "approved_at": stamp(p.approved_at), "fill_time": stamp(p.fill_time), "fill_price": p.fill_price,
        "exit_time": stamp(p.exit_time), "exit_price": p.exit_price, "exit_reason": p.exit_reason,
        "pnl": p.pnl, "r_multiple": p.r_multiple, "bars_held": p.bars_held, "reason": p.reason,
        "decision_id": p.decision_id,
    }


def _risk_payload(symbol, market, side, entry, stop, target):
    return {"action": "BUY" if side == "long" else "SELL", "instrument": symbol, "market": market,
            "trade_plan": {"entry": entry, "stop_loss": stop, "take_profit": target, "risk_reward": 0}}


def _risk_error(verdict):
    return PaperError("The risk engine rejected this trade: " + " ".join(verdict["reasons"]))


def _scaled(sizing, scale, market):
    units, lots, risk = sizing["units"], sizing["lots"], sizing["risk_amount"]
    if scale >= 0.999:
        return units, lots, risk
    if lots is not None:  # forex trades in 0.01 lot steps
        new_lots = math.floor(lots * scale * 100 + 1e-9) / 100
        if new_lots < 0.01:
            raise PaperError("That size is below the minimum lot of 0.01.")
        return new_lots * LOT_SIZE, new_lots, risk * new_lots / lots
    new_units = math.floor(units * scale) if market == "stocks" else units * scale
    if new_units < 1 and market == "stocks":
        raise PaperError("That size is less than one share.")
    return new_units, None, risk * new_units / units


def propose(user, decision, source="manual", now=None):
    """Turn a BUY or SELL decision into a pending proposal (or a working order, for scan signals with Mode B on)."""
    now = now or timezone.now()
    payload = decision.payload or {}
    plan = payload.get("trade_plan")
    last_candle = (payload.get("data") or {}).get("last_candle")
    action = payload.get("action") or decision.action
    if decision.user_id != user.id:
        raise PaperError("This decision belongs to another user.")
    if action not in ("BUY", "SELL") or not plan or not last_candle:
        raise PaperError("Only BUY or SELL decisions with a complete trade plan can be proposed.")

    instrument = decision.instrument
    existing = PaperPosition.objects.filter(user=user, instrument=instrument, status__in=ACTIVE).first()
    if existing:
        raise PaperError(f"You already have a {existing.status} paper position or proposal on {instrument.symbol}.")

    side = "long" if action == "BUY" else "short"
    verdict = assess_decision(_risk_payload(instrument.symbol, instrument.market, side, plan["entry"],
                                            plan["stop_loss"], plan["take_profit"]), user)
    if not verdict["approved"]:
        raise _risk_error(verdict)
    sizing = verdict["sizing"]

    automatic = source == "scan" and get_settings(user).automation_enabled
    position = PaperPosition.objects.create(
        user=user, decision=decision, instrument=instrument, side=side,
        status=PaperPosition.Status.WORKING if automatic else PaperPosition.Status.PENDING, source=source,
        planned_entry=plan["entry"], stop_loss=plan["stop_loss"], take_profit=plan["take_profit"],
        units=sizing["units"], lots=sizing["lots"], planned_risk=sizing["risk_amount"],
        evidence_score=decision.evidence_score, signal_candle=datetime.fromisoformat(last_candle),
        max_candles=_cfg().get("MAX_CANDLES", 24),
        spread_pct=_cfg().get("SPREAD_PCT", {}).get(instrument.market, 0.02),
        pending_until=None if automatic else now + timedelta(hours=_cfg().get("PENDING_HOURS", 4)),
        approved_at=now if automatic else None)

    title = (f"Paper order placed by automation: {action} {instrument.symbol}" if automatic
             else f"Paper trade proposal: {action} {instrument.symbol}")
    body = (f"Entry about {plan['entry']}, stop {plan['stop_loss']}, target {plan['take_profit']}, "
            f"risking {sizing['risk_amount']:.2f}. "
            + ("It will fill at the next candle's open." if automatic
               else "Approve or reject it on the Positions page."))
    notify(user, "position", title, body, {"link": "/positions/", "position_id": position.id},
           dedupe_key=f"proposal:{position.id}")
    return position

def propose_from_scan(run, now=None):
    """After a scan, propose the strong, risk-approved BUY and SELL results."""
    if run.user is None or run.status != "completed":
        return []
    from trading_bots.log import record  # local imports avoid a circular import
    from trading_bots.mirror import mirror_position
    from trading_bots.rules import automation_gate

    created = []
    minimum = _cfg().get("MIN_EVIDENCE", 0.70)
    automation_on = get_settings(run.user).automation_enabled
    for result in run.results.filter(status="analysed", action__in=("BUY", "SELL")).select_related("decision", "instrument"):
        if result.decision is None or (result.evidence_score or 0) < minimum:
            record(run, result, "skipped", "below the minimum evidence score")
            continue
        if automation_on:
            allowed, reason = automation_gate(run.user, result.instrument, result.evidence_score)
            if not allowed:
                record(run, result, "skipped", "bot limit: " + reason)
                continue
        try:
            position = propose(run.user, result.decision, source="scan", now=now)
        except PaperError as exc:
            record(run, result, "skipped", str(exc))  # duplicates and risk rejections are normal
            continue
        created.append(position)
        automatic = getattr(position, "status", "") == "working"
        record(run, result, "order_placed" if automatic else "proposal_created")
        if automatic:  # an automatic order: mirror it to Alpaca paper when that switch is on
            outcome, why = mirror_position(run.user, position)
            if outcome != "off":
                record(run, result, outcome, why)
    return created

def _get(user, position_id, *statuses):
    position = PaperPosition.objects.filter(pk=position_id, user=user).select_related("instrument").first()
    if position is None:
        raise LookupError("Position not found.")
    if statuses and position.status not in statuses:
        raise PaperError(f"This position is {position.status}, so that action is not available.")
    return position


def _finish(position, status, reason, now=None):
    position.status, position.reason = status, reason[:300]
    position.save(update_fields=["status", "reason"])


def approve(user, position_id, size_scale=1.0, now=None):
    now = now or timezone.now()
    position = _get(user, position_id, "pending")
    if position.pending_until and now > position.pending_until:
        _finish(position, "expired", "The proposal was not approved in time.")
        raise PaperError("This proposal expired before it was approved.")
    if isinstance(size_scale, bool) or not isinstance(size_scale, (int, float)) or not 0 < size_scale <= 1:
        raise PaperError("size_scale must be between 0 and 1.")

    market = position.instrument.market
    verdict = assess_decision(_risk_payload(position.instrument.symbol, market, position.side,
                                            position.planned_entry, position.stop_loss, position.take_profit), user)
    if not verdict["approved"]:
        raise _risk_error(verdict)
    units, lots, risk = _scaled(verdict["sizing"], float(size_scale), market)

    position.units, position.lots, position.planned_risk = units, lots, risk
    position.status, position.approved_at = PaperPosition.Status.WORKING, now
    position.save()
    return position


def reject(user, position_id):
    position = _get(user, position_id, "pending")
    _finish(position, "rejected", "Rejected by you.")
    return position


def ignore(user, position_id):
    position = _get(user, position_id, "pending")
    _finish(position, "ignored", "Ignored by you.")
    return position


def cancel(user, position_id):
    position = _get(user, position_id, "working")
    _finish(position, "cancelled", "Cancelled by you before it filled.")
    return position


def _record_close(position, metrics, exit_price, exit_time, reason, now):
    position.status, position.exit_price, position.exit_time = "closed", exit_price, exit_time
    position.exit_reason, position.pnl = reason, metrics["pnl"]
    position.r_multiple, position.spread_cost = metrics["r_multiple"], metrics["spread_cost"]
    position.save()
    record_trade_result(position.user, metrics["pnl"], now)  # updates equity, streak and the circuit breakers
    record_closed_position(position)

    symbol, side = position.instrument.symbol, position.side
    title = {"target": f"Take-profit reached: {symbol} {side} paper trade",
             "stop": f"Stop-loss triggered: {symbol} {side} paper trade",
             "timeout": f"Time exit: {symbol} {side} paper trade",
             "manual": f"Closed manually: {symbol} {side} paper trade"}[reason]
    r = f"{position.r_multiple:+.2f}R, " if position.r_multiple is not None else ""
    notify(position.user, "position", title,
           f"Filled at {position.fill_price:.6g}, closed at {exit_price:.6g}: {r}{metrics['pnl']:+,.2f} USD "
           f"after {position.bars_held} candles. This is a paper trade.",
           {"link": "/journal/", "position_id": position.id},
           severity="warning" if reason == "stop" else "info", dedupe_key=f"closed:{position.id}")


def close_position(user, position_id, candle_source=None, now=None):
    """Close an open position at the latest candle close."""
    now = now or timezone.now()
    position = _get(user, position_id, "open")
    candles = (candle_source or default_candles)(position.instrument)
    if not candles:
        raise PaperError("There is no price data to close this position with.")
    latest = max(candles, key=lambda c: c.timestamp)
    metrics = close_metrics(position.instrument.symbol, position.instrument.market, position.side, position.units,
                            position.fill_price, position.open_price or position.fill_price, position.stop_loss,
                            latest.close)
    _record_close(position, metrics, latest.close, latest.timestamp, "manual", now)
    return position


def close_all(user, candle_source=None, now=None):
    counts = {"cancelled": 0, "closed": 0, "failed": 0}
    for position in PaperPosition.objects.filter(user=user, status__in=ACTIVE).select_related("instrument"):
        if position.status in ("pending", "working"):
            _finish(position, "cancelled", "Cancelled by close-all.")
            counts["cancelled"] += 1
            continue
        try:
            close_position(user, position.id, candle_source, now)
            counts["closed"] += 1
        except PaperError:
            counts["failed"] += 1
    return counts


def process_positions(candle_source=None, now=None):
    """Move proposals, orders and positions forward using the latest candles. Safe to run repeatedly."""
    now = now or timezone.now()
    source = candle_source or default_candles
    fetched, summary = {}, {"expired": 0, "cancelled": 0, "opened": 0, "closed": 0}
    cfg = _cfg()

    for position in PaperPosition.objects.filter(status__in=ACTIVE).select_related("instrument", "user"):
        user, instrument = position.user, position.instrument
        if position.status == "pending":
            if position.pending_until and now > position.pending_until:
                _finish(position, "expired", "The proposal was not approved in time.")
                summary["expired"] += 1
            continue
        if position.status == "working" and get_account(user).kill_switch:
            _finish(position, "cancelled", "The emergency stop was active, so the order was cancelled.")
            summary["cancelled"] += 1
            continue

        symbol = instrument.symbol
        if symbol not in fetched:
            try:
                fetched[symbol] = source(instrument)
            except Exception:  # provider trouble: try again next time
                fetched[symbol] = None
        if fetched[symbol] is None:
            continue

        result = simulate_position(
            symbol=symbol, market=instrument.market, side=position.side, stop=position.stop_loss,
            target=position.take_profit, units=position.units, approved_at=position.approved_at,
            candles=fetched[symbol], now=now, spread_pct=position.spread_pct,
            fill_window_hours=cfg.get("FILL_WINDOW_HOURS", 3), max_candles=position.max_candles)

        state = result["state"]
        if state in ("expired", "cancelled"):
            _finish(position, state, result["reason"])
            summary[state] += 1
            notify(user, "position", f"Paper order {state}: {symbol}", result["reason"],
                   {"link": "/positions/"}, dedupe_key=f"{state}:{position.id}")
        elif state in ("open", "closed"):
            was_working = position.status == "working"
            position.fill_time, position.fill_price = result["fill_time"], result["fill_price"]
            position.open_price, position.bars_held = result["open_price"], result["bars_held"]
            if state == "open":
                position.status = "open"
                position.save()
                if was_working:
                    summary["opened"] += 1
                    notify(user, "position", f"Paper position opened: {position.side} {symbol}",
                           f"Filled at {position.fill_price:.6g} (the candle open plus the spread).",
                           {"link": "/positions/"}, dedupe_key=f"opened:{position.id}")
            else:
                _record_close(position, result, result["exit_price"], result["exit_time"],
                              result["exit_reason"], now)
                summary["closed"] += 1
    return summary


def overview(user):
    mine = PaperPosition.objects.filter(user=user).select_related("instrument")
    return {
        "settings": {"automation_enabled": get_settings(user).automation_enabled},
        "kill_switch": get_account(user).kill_switch,
        "pending": [position_dict(p) for p in mine.filter(status="pending")],
        "working": [position_dict(p) for p in mine.filter(status="working")],
        "open": [position_dict(p) for p in mine.filter(status="open")],
        "recent": [position_dict(p) for p in mine.exclude(status__in=ACTIVE).order_by("-id")[:10]],
    }