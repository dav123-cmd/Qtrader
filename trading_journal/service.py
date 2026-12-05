from datetime import timedelta

from django.utils import timezone

from .models import JournalEntry


def record_closed_position(position):
    decision = position.decision
    payload = decision.payload if decision else {}
    entry, _ = JournalEntry.objects.get_or_create(position=position, defaults={
        "user": position.user, "symbol": position.instrument.symbol, "market": position.instrument.market,
        "side": position.side, "source": position.source,
        "ai_action": "BUY" if position.side == "long" else "SELL",
        "evidence_score": position.evidence_score, "entry_reason": payload.get("explanation", ""),
        "exit_reason": position.exit_reason, "entry_time": position.fill_time, "exit_time": position.exit_time,
        "entry_price": position.fill_price, "exit_price": position.exit_price,
        "stop_loss": position.stop_loss, "take_profit": position.take_profit, "units": position.units,
        "lots": position.lots, "pnl": position.pnl, "r_multiple": position.r_multiple,
        "spread_cost": position.spread_cost, "bars_held": position.bars_held,
    })
    return entry


def entry_dict(e):
    stamp = lambda value: value.isoformat() if value else None  # noqa: E731
    return {"id": e.id, "symbol": e.symbol, "market": e.market, "side": e.side, "source": e.source,
            "evidence_score": e.evidence_score, "entry_reason": e.entry_reason, "exit_reason": e.exit_reason,
            "entry_time": stamp(e.entry_time), "exit_time": stamp(e.exit_time), "entry_price": e.entry_price,
            "exit_price": e.exit_price, "stop_loss": e.stop_loss, "take_profit": e.take_profit,
            "units": e.units, "lots": e.lots, "pnl": e.pnl, "r_multiple": e.r_multiple,
            "spread_cost": e.spread_cost, "bars_held": e.bars_held, "notes": e.notes}


def summary(user, period="all", now=None):
    now = now or timezone.now()
    entries = JournalEntry.objects.filter(user=user)
    days = {"week": 7, "month": 30}.get(period)
    if days:
        entries = entries.filter(created_at__gte=now - timedelta(days=days))
    rows = list(entries)
    n = len(rows)
    if n == 0:
        return {"period": period, "trades": 0}

    pnls = [r.pnl for r in rows]
    rs = [r.r_multiple for r in rows if r.r_multiple is not None]
    by_market = {}
    for r in rows:
        bucket = by_market.setdefault(r.market, {"trades": 0, "pnl": 0.0, "r": []})
        bucket["trades"] += 1
        bucket["pnl"] += r.pnl
        if r.r_multiple is not None:
            bucket["r"].append(r.r_multiple)
    by_exit = {}
    for r in rows:
        by_exit[r.exit_reason] = by_exit.get(r.exit_reason, 0) + 1
    return {
        "period": period, "trades": n,
        "winners": sum(1 for p in pnls if p > 0),
        "hit_rate": sum(1 for p in pnls if p > 0) / n,
        "total_pnl": sum(pnls), "mean_r": sum(rs) / len(rs) if rs else None,
        "best": max(pnls), "worst": min(pnls),
        "avg_bars": sum(r.bars_held for r in rows) / n,
        "total_spread_cost": sum(r.spread_cost or 0 for r in rows),
        "by_exit_reason": by_exit,
        "by_market": {m: {"trades": b["trades"], "pnl": b["pnl"],
                          "mean_r": sum(b["r"]) / len(b["r"]) if b["r"] else None} for m, b in by_market.items()},
    }