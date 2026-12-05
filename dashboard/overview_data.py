from datetime import datetime, timedelta, timezone as dt_timezone

from django.db.models import Count
from django.utils import timezone

from . import status as sys_status

STALE_MINUTES = 15


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def internal_account(user, now):
    from paper_trading.models import PaperPosition
    from risk_management import service as risk_service
    from risk_management.models import RiskAccount
    from trading_journal.models import JournalEntry

    risk_service.get_account(user, now)  # creates the account and applies the daily reset
    account = RiskAccount.objects.get(user=user)
    counts = dict(PaperPosition.objects.filter(user=user).values_list("status").annotate(n=Count("id")))
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    realized = sum(JournalEntry.objects.filter(user=user, exit_time__gte=start).values_list("pnl", flat=True))
    day_start = account.day_start_equity or 0
    peak = account.peak_equity or 0
    return {
        "equity": account.equity,
        "starting_equity": account.starting_equity,
        "day_change": account.equity - day_start,
        "day_change_pct": (account.equity / day_start - 1) * 100 if day_start else None,
        "realized_today": realized,
        "total_change": account.equity - account.starting_equity,
        "drawdown_pct": (peak - account.equity) / peak * 100 if peak else 0.0,
        "open_positions": counts.get("open", 0),
        "working": counts.get("working", 0),
        "pending_approval": counts.get("pending", 0),
        "kill_switch": account.kill_switch,
        "kill_reason": account.kill_reason,
        "loss_streak": account.consecutive_losses,
    }


def alpaca_accounts(user, now):
    from trade_execution.models import BrokerConnection

    rows = []
    for conn in BrokerConnection.objects.filter(user=user, enabled=True):
        a = conn.account or {}
        equity, last_equity = _num(a.get("equity")), _num(a.get("last_equity"))
        synced = conn.last_synced
        age = (now - synced).total_seconds() / 60 if synced else None
        rows.append({
            "label": conn.label, "mode": conn.mode, "status": a.get("status"),
            "equity": equity, "buying_power": _num(a.get("buying_power")),
            "day_change": equity - last_equity if equity is not None and last_equity is not None else None,
            "positions": a.get("position_count"),
            "last_synced": synced.isoformat() if synced else None,
            "age_minutes": round(age, 1) if age is not None else None,
            "stale": age is None or age > STALE_MINUTES,
            "error": conn.last_error,
        })

    def total(key):
        values = [r[key] for r in rows if r[key] is not None]
        return sum(values) if values else None

    return {"connected": bool(rows), "connections": rows, "equity": total("equity"),
            "day_change": total("day_change"), "positions": total("positions")}


def central_ai(now):
    from central_intelligence.models import Decision
    from market_scanner.models import ScanRun

    age = sys_status.heartbeat_age()
    last = Decision.objects.select_related("instrument").order_by("-created_at").first()
    scan = ScanRun.objects.filter(status="completed").exclude(finished_at=None).order_by("-finished_at").first()
    recent = last is not None and now - last.created_at < timedelta(hours=24)
    if age is not None and age <= sys_status.HEARTBEAT_MAX_AGE:
        state, note = "online", "Scheduler and worker are running"
    elif recent:
        state, note = "standby", "Manual use only: no scheduler heartbeat"
    else:
        state, note = "offline", "No scheduler heartbeat and no recent decision"
    return {
        "state": state, "note": note,
        "last_decision": None if last is None else {
            "symbol": last.instrument.symbol, "timeframe": last.trade_timeframe, "action": last.action,
            "evidence_score": last.evidence_score, "created_at": last.created_at.isoformat()},
        "last_scan": None if scan is None else {
            "finished_at": scan.finished_at.isoformat(), "analysed": scan.analysed, "status": scan.status},
    }


def weekly_pnl(user, now, weeks=12):
    from trading_journal.models import JournalEntry

    today = now.date()
    first = today - timedelta(days=today.weekday()) - timedelta(weeks=weeks - 1)
    start = datetime.combine(first, datetime.min.time(), tzinfo=dt_timezone.utc)
    totals = {first + timedelta(weeks=i): [0.0, 0] for i in range(weeks)}
    rows = JournalEntry.objects.filter(user=user, exit_time__gte=start).values_list("pnl", "exit_time")
    for pnl, exit_time in rows:
        monday = exit_time.date() - timedelta(days=exit_time.weekday())
        if monday in totals:
            totals[monday][0] += pnl
            totals[monday][1] += 1
    return {
        "labels": [d.strftime("%d %b") for d in totals],
        "values": [round(v[0], 2) for v in totals.values()],
        "trades": [v[1] for v in totals.values()],
        "has_data": any(v[1] for v in totals.values()),
    }


def build_overview(user, now=None):
    now = now or timezone.now()
    return {
        "internal": internal_account(user, now),
        "alpaca": alpaca_accounts(user, now),
        "central_ai": central_ai(now),
        "weekly_pnl": weekly_pnl(user, now),
        "generated_at": now.isoformat(),
    }