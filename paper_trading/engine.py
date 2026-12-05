from datetime import timedelta

from risk_management.sizing import CalculationError


def pnl_usd(symbol, market, side, units, entry, exit_price):
    move = (exit_price - entry) * (1 if side == "long" else -1)
    if market == "forex" and len(symbol) == 6:
        base, quote = symbol[:3], symbol[3:]
        if quote == "USD":
            return units * move
        if base == "USD":
            return units * move / exit_price  # the profit is in the quote currency; convert to USD
        raise CalculationError(f"{symbol} is a cross pair and cannot be valued here.")
    return units * move


def apply_spread(side, price, spread_pct):
    """The spread is paid once, at entry: buyers pay above the open, sellers receive below it."""
    return price * (1 + spread_pct / 100) if side == "long" else price * (1 - spread_pct / 100)


def close_metrics(symbol, market, side, units, fill, open_price, stop, exit_price):
    pnl = pnl_usd(symbol, market, side, units, fill, exit_price)
    risk = -pnl_usd(symbol, market, side, units, fill, stop)
    spread_cost = pnl_usd(symbol, market, side, units, open_price, exit_price) - pnl
    return {"pnl": pnl, "risk_usd": risk, "r_multiple": pnl / risk if risk > 0 else None,
            "spread_cost": spread_cost}


def simulate_position(*, symbol, market, side, stop, target, units, approved_at, candles, now, spread_pct,
                      fill_window_hours=3, max_candles=24, candle_seconds=3600):
    """Recompute a position's whole life from its candles. It is stateless, so running it twice is safe.

    state is one of: waiting, expired, cancelled, open, closed.
    """
    window = timedelta(hours=fill_window_hours)
    later = sorted((c for c in candles if c.timestamp >= approved_at), key=lambda c: c.timestamp)
    if not later:
        if now > approved_at + window:
            return {"state": "expired", "reason": "No candle opened within the fill window; the market may be closed."}
        return {"state": "waiting"}
    first = later[0]
    if first.timestamp > approved_at + window:
        return {"state": "expired",
                "reason": "The first candle after approval opened too late (market closed or a data gap)."}

    long = side == "long"
    fill = apply_spread(side, first.open, spread_pct)
    low_bound, high_bound = (stop, target) if long else (target, stop)
    if min(first.open, fill) <= low_bound or max(first.open, fill) >= high_bound:
        return {"state": "cancelled",
                "reason": "The opening price was already beyond the stop or the target, so the order was cancelled."}

    base = {"fill_time": first.timestamp, "fill_price": fill, "open_price": first.open}
    exit_price = exit_reason = exit_time = None
    bars = 0
    for k, candle in enumerate(later[:max_candles]):
        bars = k + 1
        stop_hit = candle.low <= stop if long else candle.high >= stop
        target_hit = candle.high >= target if long else candle.low <= target
        if stop_hit:  # a candle touching both counts as a stop
            gapped = candle.open <= stop if long else candle.open >= stop
            exit_price, exit_reason, exit_time = (candle.open if gapped else stop), "stop", candle.timestamp
            break
        if target_hit:
            gapped = candle.open >= target if long else candle.open <= target
            exit_price, exit_reason, exit_time = (candle.open if gapped else target), "target", candle.timestamp
            break

    if exit_reason is None:
        if len(later) < max_candles:
            return {"state": "open", "bars_held": bars, **base}
        last = later[max_candles - 1]
        exit_price, exit_reason = last.close, "timeout"
        exit_time = last.timestamp + timedelta(seconds=candle_seconds)

    metrics = close_metrics(symbol, market, side, units, fill, first.open, stop, exit_price)
    return {"state": "closed", "exit_price": exit_price, "exit_reason": exit_reason, "exit_time": exit_time,
            "bars_held": bars, **base, **metrics}