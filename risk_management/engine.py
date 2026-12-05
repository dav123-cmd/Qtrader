import math
from dataclasses import dataclass

from .exposure import exposures
from .limits import Limits
from .sizing import LOT_SIZE, CalculationError, position_size

MIN_SCALE = 0.25      # a trade is never shrunk below this share of its normal size; it is rejected instead
WARN_FRACTION = 0.75


@dataclass(frozen=True)
class AccountState:
    equity: float
    peak_equity: float
    day_start_equity: float
    consecutive_losses: int = 0
    kill_switch: bool = False
    kill_reason: str = ""


def account_metrics(account):
    drawdown = ((account.peak_equity - account.equity) / account.peak_equity * 100
                if account.peak_equity > 0 else 0.0)
    daily_loss = max(0.0, account.day_start_equity - account.equity)
    daily_loss_pct = daily_loss / account.day_start_equity * 100 if account.day_start_equity > 0 else 0.0
    return {"drawdown_pct": max(0.0, drawdown), "daily_loss": daily_loss, "daily_loss_pct": daily_loss_pct}


def _level(value, limit):
    return "fail" if value >= limit else "warn" if value >= WARN_FRACTION * limit else "pass"


def _count_level(count, limit):
    if count >= limit:
        return "fail"
    return "warn" if limit - 1 >= 1 and count >= limit - 1 else "pass"


def evaluate_trade(symbol, market, side, entry, stop, account, limits: Limits, positions):
    """Pure function: no database. Returns the verdict with size, checks and reasons."""
    metrics = account_metrics(account)
    open_risk = sum(p.risk_amount for p in positions)
    usage = {
        "equity": account.equity,
        "drawdown_pct": round(metrics["drawdown_pct"], 2), "max_drawdown_pct": limits.max_drawdown_pct,
        "daily_loss_pct": round(metrics["daily_loss_pct"], 2), "max_daily_loss_pct": limits.max_daily_loss_pct,
        "open_positions": len(positions), "max_open_positions": limits.max_open_positions,
        "open_risk": round(open_risk, 2),
        "open_risk_pct": round(open_risk / account.equity * 100, 2) if account.equity > 0 else 0.0,
        "max_total_open_risk_pct": limits.max_total_open_risk_pct,
        "consecutive_losses": account.consecutive_losses, "max_consecutive_losses": limits.max_consecutive_losses,
        "risk_per_trade_pct": limits.risk_per_trade_pct, "max_leverage": limits.max_leverage,
    }
    checks, reasons, notes = [], [], []

    def check(name, result, detail):
        checks.append({"name": name, "result": result, "detail": detail})
        if result == "fail":
            reasons.append(detail)

    def verdict(status, sizing=None, scale=1.0):
        return {"status": status, "approved": status in ("approved", "reduced"), "checks": checks,
                "reasons": reasons, "notes": notes, "sizing": sizing, "usage": usage,
                "size_scale": round(scale, 4)}

    # 1. Emergency stop and sanity checks end the evaluation immediately
    if account.kill_switch:
        check("emergency_stop", "fail", "Emergency stop is active"
              + (f": {account.kill_reason}" if account.kill_reason else "")
              + ". Resume trading from the Risk Management page.")
        return verdict("rejected")
    check("emergency_stop", "pass", "Trading is enabled.")

    if account.equity <= 0:
        check("account", "fail", "Account equity is zero or negative.")
        return verdict("rejected")

    distance = abs(entry - stop)
    protective = stop < entry if side == "long" else stop > entry
    if entry <= 0 or stop <= 0 or distance == 0 or not protective:
        check("trade_plan", "fail", "The stop-loss must be on the protective side of the entry and at a different price.")
        return verdict("rejected")
    check("trade_plan", "pass", "The stop-loss is on the protective side of the entry.")

    # 2. Account-level limits
    dd, limit = metrics["drawdown_pct"], limits.max_drawdown_pct
    level = _level(dd, limit)
    check("drawdown", level, {"fail": f"Maximum drawdown reached: {dd:.1f}% against a limit of {limit:g}%.",
                              "warn": f"Drawdown is {dd:.1f}% against a limit of {limit:g}%.",
                              "pass": f"Drawdown {dd:.1f}% of a {limit:g}% limit."}[level])

    pct, limit = metrics["daily_loss_pct"], limits.max_daily_loss_pct
    level = _level(pct, limit)
    check("daily_loss", level, {"fail": f"Daily loss limit reached: {pct:.1f}% against a limit of {limit:g}%.",
                                "warn": f"Today's loss is {pct:.1f}% against a limit of {limit:g}%.",
                                "pass": f"Today's loss {pct:.1f}% of a {limit:g}% limit."}[level])

    n, limit = account.consecutive_losses, limits.max_consecutive_losses
    level = _count_level(n, limit)
    check("loss_streak", level, {"fail": f"Loss streak limit reached: {n} consecutive losses (limit {limit}).",
                                 "warn": f"{n} consecutive losses; the limit is {limit}.",
                                 "pass": f"{n} consecutive losses of a {limit} limit."}[level])

    n, limit = len(positions), limits.max_open_positions
    level = _count_level(n, limit)
    check("open_positions", level, {"fail": f"Too many open positions: {n} (limit {limit}).",
                                    "warn": f"{n} open positions; the limit is {limit}.",
                                    "pass": f"{n} open positions of a {limit} limit."}[level])

    # 3. Correlated exposure, direction-aware
    conflicts = []
    for cluster, sign in exposures(symbol, market, side):
        count = sum(1 for p in positions for pair in exposures(p.symbol, p.market, p.side) if pair == (cluster, sign))
        if count >= limits.max_correlated:
            conflicts.append(f"{count} open position(s) are already {'long' if sign > 0 else 'short'} {cluster}")
    if conflicts:
        check("correlation", "fail", "Too much correlated exposure: " + "; ".join(conflicts)
              + f" (limit {limits.max_correlated}).")
    else:
        check("correlation", "pass", "No crowded exposure.")

    if reasons:
        return verdict("rejected")

    # 4. Risk budget: the trade is shrunk to fit what is left, or rejected if too little remains
    intended = account.equity * limits.risk_per_trade_pct / 100
    remaining_total = account.equity * limits.max_total_open_risk_pct / 100 - open_risk
    remaining_daily = account.day_start_equity * limits.max_daily_loss_pct / 100 - metrics["daily_loss"] - open_risk
    allowed = min(intended, remaining_total, remaining_daily)
    scale = max(0.0, allowed / intended)
    if scale < MIN_SCALE:
        check("risk_budget", "fail", f"Not enough risk budget left: {max(allowed, 0):.2f} available against a "
                                     f"normal {intended:.2f} per trade.")
        return verdict("rejected")
    if scale < 1:
        message = (f"Risk budget limits this trade to {scale:.0%} of the normal size "
                   f"({allowed:.2f} available against {intended:.2f}).")
        notes.append(message)
        check("risk_budget", "warn", message)
    else:
        check("risk_budget", "pass", "Within the per-trade, daily and total risk budgets.")
    risk_amount = intended * scale

    # 5. Position size, then the leverage cap
    def size(amount):
        raw = position_size(symbol, market, account.equity, amount / account.equity * 100, entry, stop)
        units, lots, factor = raw["units"], raw["lots"], 1.0
        if lots is not None:  # forex trades in 0.01 lot steps, always rounded down
            rounded = math.floor(lots * 100 + 1e-9) / 100
            factor = (rounded * LOT_SIZE) / units if units > 0 else 0.0
            units, lots = rounded * LOT_SIZE, rounded
        return {"units": units, "lots": lots, "risk_amount": raw["actual_risk"] * factor,
                "notional": raw["notional"] * factor}

    try:
        sizing = size(risk_amount)
        leverage = sizing["notional"] / account.equity
        if leverage > limits.max_leverage + 1e-9:
            factor = limits.max_leverage / leverage
            scale *= factor
            if scale < MIN_SCALE:
                check("leverage", "fail", f"Leverage would be {leverage:.1f}x against a limit of "
                                          f"{limits.max_leverage:g}x, and fitting the limit would leave less than "
                                          f"{MIN_SCALE:.0%} of the normal size.")
                return verdict("rejected")
            risk_amount *= factor
            sizing = size(risk_amount)
            leverage = sizing["notional"] / account.equity
            message = f"The leverage limit of {limits.max_leverage:g}x reduced the trade to {scale:.0%} of the normal size."
            notes.append(message)
            check("leverage", "warn", message)
        else:
            check("leverage", "pass", f"Leverage {leverage:.1f}x of a {limits.max_leverage:g}x limit.")
    except CalculationError as exc:
        check("sizing", "fail", str(exc))
        return verdict("rejected")

    if market == "forex" and sizing["lots"] is not None and sizing["lots"] < 0.01:
        check("sizing", "fail", "The risk budget is too small for the minimum lot size of 0.01.")
        return verdict("rejected")
    if market == "stocks" and sizing["units"] < 1:
        check("sizing", "fail", "The risk budget is too small to buy even one share.")
        return verdict("rejected")
    if sizing["units"] <= 0:
        check("sizing", "fail", "The risk budget is too small for any position.")
        return verdict("rejected")
    check("sizing", "pass", "The position size fits all limits.")

    final = {
        "units": round(sizing["units"], 4), "lots": sizing["lots"],
        "risk_amount": round(sizing["risk_amount"], 2),
        "risk_pct": round(sizing["risk_amount"] / account.equity * 100, 3),
        "notional": round(sizing["notional"], 2), "leverage": round(leverage, 2),
        "stop_distance_pct": round(distance / entry * 100, 4), "size_scale": round(scale, 4),
    }
    return verdict("reduced" if scale < 0.999 else "approved", final, scale)