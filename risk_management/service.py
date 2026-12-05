import json
from dataclasses import asdict

from django.conf import settings
from django.utils import timezone

from accounts.models import AuditLog
from notifications.service import notify

from .engine import AccountState, account_metrics, evaluate_trade
from .exposure import open_positions
from .limits import HARD_CAPS, INTEGER_LIMITS, PROFILES, resolve_limits
from .models import RiskAccount


class RiskError(ValueError):
    pass


def _default_equity():
    return float(getattr(settings, "RISK", {}).get("DEFAULT_EQUITY", 10000.0))


def _audit(user, action, detail, ip=None):
    AuditLog.objects.create(user=user, action=action, ip_address=ip, detail=detail[:500])


def get_account(user, now=None):
    """The user's risk account. A new UTC day resets the day's starting equity."""
    now = now or timezone.now()
    equity = _default_equity()
    account, _ = RiskAccount.objects.get_or_create(
        user=user, defaults={"starting_equity": equity, "equity": equity, "peak_equity": equity,
                             "day_start_equity": equity, "day": now.date()})
    if account.day != now.date():
        account.day, account.day_start_equity = now.date(), account.equity
        account.save(update_fields=["day", "day_start_equity", "updated_at"])
    return account


def snapshot(account):
    return AccountState(equity=account.equity, peak_equity=account.peak_equity,
                        day_start_equity=account.day_start_equity,
                        consecutive_losses=account.consecutive_losses,
                        kill_switch=account.kill_switch, kill_reason=account.kill_reason)


def _profile(user):
    return getattr(user, "risk_profile", None) or "conservative"


def engage_kill_switch(user, reason, ip=None, automatic=False):
    """Returns True if it was newly engaged."""
    account = get_account(user)
    if account.kill_switch:
        return False
    account.kill_switch, account.kill_reason, account.kill_at = True, reason[:300], timezone.now()
    account.save(update_fields=["kill_switch", "kill_reason", "kill_at", "updated_at"])
    _audit(user, "risk_kill_switch_on", reason + (" (automatic)" if automatic else ""), ip)
    notify(user, "system", "Emergency stop engaged",
           reason + " Every trade is rejected until you resume trading from the Risk Management page.",
           {"link": "/risk/"}, severity="critical")
    return True


def resume_trading(user, ip=None):
    account = get_account(user)
    if not account.kill_switch:
        return False
    account.kill_switch, account.kill_reason, account.kill_at = False, "", None
    account.save(update_fields=["kill_switch", "kill_reason", "kill_at", "updated_at"])
    _audit(user, "risk_kill_switch_off", "Trading resumed by the user.", ip)
    return True


def reset_loss_streak(user, ip=None):
    account = get_account(user)
    account.consecutive_losses = 0
    account.save(update_fields=["consecutive_losses", "updated_at"])
    _audit(user, "risk_streak_reset", "Loss streak reset by the user.", ip)
    return account


def reset_account(user, equity, ip=None):
    """Sets a fresh virtual balance. History (peak, day start, loss streak) is reset with it."""
    if equity <= 0:
        raise RiskError("The balance must be greater than zero.")
    account = get_account(user)
    account.starting_equity = account.equity = account.peak_equity = account.day_start_equity = float(equity)
    account.day, account.consecutive_losses = timezone.now().date(), 0
    account.save()
    _audit(user, "risk_account_reset", f"Virtual account reset to {equity:,.2f}.", ip)
    return account


def update_limits(user, overrides, ip=None):
    if not isinstance(overrides, dict):
        raise RiskError("overrides must be an object.")
    cleaned = {}
    for key, value in overrides.items():
        if key not in HARD_CAPS:
            raise RiskError(f"Unknown limit: {key}")
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise RiskError(f"{key} must be a number.")
        if value <= 0:
            raise RiskError(f"{key} must be greater than zero.")
        if key in INTEGER_LIMITS and int(value) != value:
            raise RiskError(f"{key} must be a whole number.")
        if value > HARD_CAPS[key]:
            raise RiskError(f"{key} cannot exceed {HARD_CAPS[key]:g}. That is a hard cap that cannot be overridden.")
        cleaned[key] = int(value) if key in INTEGER_LIMITS else float(value)
    account = get_account(user)
    account.limit_overrides = cleaned
    account.save(update_fields=["limit_overrides", "updated_at"])
    _audit(user, "risk_limits_changed", json.dumps(cleaned), ip)
    return account


def _enforce_breakers(user, account):
    limits, _ = resolve_limits(_profile(user), account.limit_overrides)
    drawdown = account_metrics(snapshot(account))["drawdown_pct"]
    if drawdown >= limits.max_drawdown_pct:
        engage_kill_switch(user, f"Maximum drawdown reached ({drawdown:.1f}% against a limit of "
                                 f"{limits.max_drawdown_pct:g}%).", automatic=True)


def record_trade_result(user, pnl, now=None):
    """Called when a (paper) trade closes. Updates equity, peak, loss streak and the circuit breakers."""
    account = get_account(user, now)
    account.equity += pnl
    account.peak_equity = max(account.peak_equity, account.equity)
    if pnl < 0:
        account.consecutive_losses += 1
    elif pnl > 0:
        account.consecutive_losses = 0
    account.save()
    _enforce_breakers(user, account)
    account.refresh_from_db()
    return account


def risk_overview(user):
    account = get_account(user)
    profile = _profile(user)
    limits, clamped = resolve_limits(profile, account.limit_overrides)
    positions = open_positions(user)
    state = snapshot(account)
    metrics = account_metrics(state)
    open_risk = sum(p.risk_amount for p in positions)
    return {
        "profile": profile,
        "account": {"equity": account.equity, "peak_equity": account.peak_equity,
                    "starting_equity": account.starting_equity, "day_start_equity": account.day_start_equity,
                    "daily_pnl": account.equity - account.day_start_equity,
                    "consecutive_losses": account.consecutive_losses},
        "kill_switch": {"active": account.kill_switch, "reason": account.kill_reason,
                        "since": account.kill_at.isoformat() if account.kill_at else None},
        "limits": asdict(limits), "defaults": PROFILES.get(profile, PROFILES["conservative"]),
        "overrides": account.limit_overrides, "clamped": clamped, "hard_caps": HARD_CAPS,
        "usage": {"daily_loss_pct": round(metrics["daily_loss_pct"], 2),
                  "drawdown_pct": round(metrics["drawdown_pct"], 2),
                  "open_positions": len(positions),
                  "open_risk_pct": round(open_risk / account.equity * 100, 2) if account.equity > 0 else 0.0,
                  "consecutive_losses": account.consecutive_losses},
        "positions": [asdict(p) for p in positions],
    }


def _note(result):
    status, sizing = result["status"], result.get("sizing")
    if status == "not_applicable":
        return "No trade to assess: the central AI did not recommend one."
    if status == "rejected":
        text = "Risk engine: REJECTED. " + " ".join(result["reasons"])
    else:
        size = (f"{sizing['lots']} lots ({sizing['units']:,.0f} units)" if sizing["lots"] is not None
                else f"{sizing['units']:,.4f} units")
        head = "APPROVED" if status == "approved" else f"APPROVED AT REDUCED SIZE ({sizing['size_scale']:.0%} of normal)"
        text = (f"Risk engine: {head}. Size {size}, risking {sizing['risk_amount']:,.2f} "
                f"({sizing['risk_pct']:.2f}% of equity), leverage {sizing['leverage']:.1f}x.")
    return text + " Execution is still disabled (paper trading and execution come in later phases)."


def assess_decision(decision, user=None):
    """The risk engine's verdict on a central-AI decision. Callers without a saved user get a stateless check."""
    profile = _profile(user)
    persisted = getattr(user, "pk", None) is not None
    account = get_account(user) if persisted else None
    limits, clamped = resolve_limits(profile, account.limit_overrides if account else {})
    if account:
        state, positions = snapshot(account), open_positions(user)
    else:
        equity = _default_equity()
        state, positions = AccountState(equity=equity, peak_equity=equity, day_start_equity=equity), []

    base = {"profile": profile, "max_risk_per_trade_pct": limits.risk_per_trade_pct,
            "execution_authorized": False, "stop_distance_pct": None,
            "limits": asdict(limits), "clamped": clamped}

    plan = decision.get("trade_plan")
    if decision.get("action") not in ("BUY", "SELL") or not plan:
        result = {**base, "status": "not_applicable", "approved": False, "checks": [], "reasons": [],
                  "notes": [], "sizing": None, "usage": None, "size_scale": None}
    else:
        verdict = evaluate_trade(decision["instrument"], decision["market"],
                                 "long" if decision["action"] == "BUY" else "short",
                                 plan["entry"], plan["stop_loss"], state, limits, positions)
        result = {**base, **verdict,
                  "stop_distance_pct": round(abs(plan["entry"] - plan["stop_loss"]) / plan["entry"] * 100, 4)}
    result["note"] = _note(result)
    return result