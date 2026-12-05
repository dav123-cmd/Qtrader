import math
from collections import Counter

BUCKETS = [(0.0, 0.70), (0.70, 0.75), (0.75, 0.80), (0.80, 1.01)]
RESOLVED = ("target_hit", "stop_hit", "expired")


def _scalar(value):
    return isinstance(value, (int, float, str, bool))


def _clean(value):
    return round(value, 4) if isinstance(value, float) else value


def flat_metrics(metrics, limit=14):
    out = {}
    for key, value in (metrics or {}).items():
        if _scalar(value):
            out[str(key)] = _clean(value)
        elif isinstance(value, dict):
            for inner, v in value.items():
                if _scalar(v):
                    out[f"{key}.{inner}"] = _clean(v)
    return dict(list(out.items())[:limit])


def r_stats(values):
    n = len(values)
    if n == 0:
        return {"n": 0, "mean_r": None, "win_rate": None, "t_naive": None, "reliability": "no data"}
    mean = sum(values) / n
    t = None
    if n > 1:
        variance = sum((v - mean) ** 2 for v in values) / (n - 1)
        if variance > 0:
            t = mean / math.sqrt(variance / n)
    reliability = ("too few (under 30)" if n < 30 else "early (30 to 99)" if n < 100
                   else "usable (100+), still check different market regimes")
    return {"n": n, "mean_r": round(mean, 4), "win_rate": round(sum(1 for v in values if v > 0) / n, 4),
            "t_naive": round(t, 2) if t is not None else None, "reliability": reliability}


def _latest(items, key_fields):
    """Items must be newest first. Keeps the newest per key."""
    seen, rows = set(), []
    for obj in items:
        key = tuple(getattr(obj, f) for f in key_fields)
        if key not in seen:
            seen.add(key)
            rows.append(obj)
    return rows


def _iso(value):
    return value.isoformat() if value else None


def models_section():
    from prediction_engine.models import ModelVersion

    versions = list(ModelVersion.objects.prefetch_related("checks"))
    rows = []
    for v in _latest(versions, ("algorithm", "side")):
        rows.append({
            "id": v.pk, "algorithm": v.algorithm, "side": v.side, "status": v.status, "reason": v.reason,
            "timeframe": v.timeframe, "threshold": v.threshold, "trained_through": _iso(v.trained_through),
            "holdout_rows": v.holdout_rows, "metrics": flat_metrics(v.metrics),
            "checks": [{"checked_at": _iso(c.checked_at), "trades": c.trades, "auc": c.auc, "mean_r": c.mean_r,
                        "t_stat": c.t_stat, "degraded": c.degraded, "detail": c.detail}
                       for c in list(v.checks.all())[:5]],
        })
    return {"attempts": dict(Counter(v.status for v in versions)), "total_attempts": len(versions), "latest": rows}


def strategies_section():
    from trading_strategies.models import StrategyVersion

    versions = list(StrategyVersion.objects.all())
    rows = [{"id": v.pk, "key": v.key, "variant": v.variant, "name": v.name, "status": v.status,
             "reason": v.reason, "dev_trades": v.dev_trades, "holdout_trades": v.holdout_trades,
             "metrics": flat_metrics(v.metrics), "created_at": _iso(v.created_at)}
            for v in _latest(versions, ("key", "variant"))]
    return {"attempts": dict(Counter(v.status for v in versions)), "total_attempts": len(versions), "latest": rows}


def signals_section():
    from market_scanner.models import SignalOutcome

    outcomes = list(SignalOutcome.objects.select_related("decision"))
    resolved = [o for o in outcomes if o.status in RESOLVED and o.r_multiple is not None]
    calibration = []
    for lo, hi in BUCKETS:
        values = [o.r_multiple for o in resolved
                  if o.decision.evidence_score is not None and lo <= o.decision.evidence_score < hi]
        calibration.append({"label": f"{lo:.2f} to {min(hi, 1.0):.2f}", **r_stats(values)})
    return {"by_status": dict(Counter(o.status for o in outcomes)), "total": len(outcomes),
            "stats": r_stats([o.r_multiple for o in resolved]), "calibration": calibration,
            "breakeven_win_rate_2r": 0.3333}


def journal_section(user):
    from trading_journal.models import JournalEntry

    entries = list(JournalEntry.objects.filter(user=user).values("source", "pnl", "r_multiple"))
    groups = {"all": entries, "scan": [e for e in entries if e["source"] == "scan"],
              "manual": [e for e in entries if e["source"] == "manual"]}
    out = {}
    for name, rows in groups.items():
        pnl = [r["pnl"] for r in rows]
        gains, losses = sum(p for p in pnl if p > 0), -sum(p for p in pnl if p < 0)
        stats = r_stats([r["r_multiple"] for r in rows if r["r_multiple"] is not None])
        stats.update({"trades": len(rows), "total_pnl": round(sum(pnl), 2),
                      "profit_factor": round(gains / losses, 2) if losses else None})
        out[name] = stats
    return out


def backtests_section():
    from backtesting.models import BacktestRun

    runs = list(BacktestRun.objects.all()[:300])
    rows = []
    for r in _latest([r for r in runs if r.status == "completed"], ("kind", "strategy")):
        results = r.results or {}
        verdict = results.get("verdict")
        rows.append({"id": r.pk, "kind": r.kind, "strategy": r.strategy, "finished_at": _iso(r.finished_at),
                     "verdict": verdict if isinstance(verdict, str) else None,
                     "summary": flat_metrics(results, 10)})
    return {"counts": dict(Counter(r.status for r in runs)), "latest": rows}


def headline(models, strategies, signals):
    validated_models = sum(1 for r in models["latest"] if r["status"] == "validated")
    validated_strategies = sum(1 for r in strategies["latest"] if r["status"] == "validated")
    if not validated_models and not validated_strategies:
        text = ("No model or strategy has passed validation. That is the normal outcome for most ideas, "
                "and nothing here justifies live money.")
    else:
        text = (f"{validated_models} model(s) and {validated_strategies} strategy variant(s) are currently "
                "validated. Keep monitoring them on new data.")
    s = signals["stats"]
    if s["n"] < 30:
        forward = f"Forward signal results: only {s['n']} resolved, too few to judge."
    else:
        forward = f"Forward signals: {s['n']} resolved, mean R {s['mean_r']:+.2f}, naive t {s['t_naive']}."
    return {"text": text, "forward": forward,
            "reminder": "A validated result is only a candidate. Trust needs 100+ forward trades on new data, with costs."}


def build_performance(user):
    models, strategies, signals = models_section(), strategies_section(), signals_section()
    return {"headline": headline(models, strategies, signals), "models": models, "strategies": strategies,
            "signals": signals, "journal": journal_section(user), "backtests": backtests_section()}