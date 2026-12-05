from django.conf import settings

from market_scanner.models import ScanResult

from .service import notify


def _config():
    return getattr(settings, "NOTIFICATIONS", {})


def _opportunity(run, result, cfg):
    if result.status != "analysed" or result.action not in ("BUY", "SELL"):
        return None
    if (result.evidence_score or 0) < cfg.get("MIN_EVIDENCE", 0.70):
        return None
    symbol = result.instrument.symbol
    payload = result.decision.payload if result.decision else {}
    plan = payload.get("trade_plan") or {}
    lines = [(payload.get("report") or {}).get("headline") or f"{result.action} {symbol}"]
    if plan:
        lines.append(f"Entry {plan['entry']}, stop {plan['stop_loss']}, target {plan['take_profit']}, "
                     f"reward-to-risk {plan['risk_reward']:.2f}")
    lines.append("A rule-based setup, not a prediction. Open the Market Scanner for the full reasoning.")
    return notify(
        run.user, "opportunity", f"{result.action} {symbol} ({run.trade_timeframe}), evidence {result.evidence_score:.2f}",
        "\n".join(lines), {"symbol": symbol, "action": result.action, "decision_id": result.decision_id,
                           "scan_run_id": run.id, "link": "/market-scanner/"},
        dedupe_key=f"opportunity:{symbol}:{result.action}:{run.trade_timeframe}",
        cooldown_hours=cfg.get("OPPORTUNITY_COOLDOWN_HOURS", 6))


def _change(run, result, cfg):
    if result.status != "analysed":
        return None
    previous = (ScanResult.objects
                .filter(instrument=result.instrument, status="analysed", run__status="completed", run_id__lt=run.id)
                .order_by("-run_id").first())
    if previous is None or previous.action not in ("BUY", "SELL") or previous.action == result.action:
        return None
    symbol = result.instrument.symbol
    reversed_side = result.action in ("BUY", "SELL")
    title = (f"{symbol}: {previous.action} setup reversed to {result.action}" if reversed_side
             else f"{symbol}: {previous.action} setup no longer qualifies (now {result.action})")
    return notify(
        run.user, "signal_change", title, "The latest full analysis no longer matches the earlier setup. "
        "Check the reasoning report before acting on the older signal.",
        {"symbol": symbol, "from": previous.action, "to": result.action, "link": "/market-scanner/"},
        severity="warning" if reversed_side else "info",
        dedupe_key=f"change:{symbol}:{previous.action}->{result.action}",
        cooldown_hours=cfg.get("CHANGE_COOLDOWN_HOURS", 6))


def _volatility(run, result, cfg):
    if result.status not in ("screened", "analysed"):
        return None
    anomaly = "anomaly" in result.tags
    if not (anomaly or "volatility_spike" in result.tags):
        return None
    symbol = result.instrument.symbol
    label = "unusual move" if anomaly else "volatility spike"
    atr = (result.prescreen or {}).get("atr_pct")
    return notify(
        run.user, "volatility", f"{symbol}: {label}",
        f"The pre-screen flagged {', '.join(t.replace('_', ' ') for t in result.tags)}."
        + (f" ATR is {atr}% of price." if atr else "") + " Stops and sizes may need extra care.",
        {"symbol": symbol, "tags": result.tags, "link": "/market-scanner/"},
        severity="warning" if anomaly else "info",
        dedupe_key=f"volatility:{symbol}:{'anomaly' if anomaly else 'spike'}",
        cooldown_hours=cfg.get("VOLATILITY_COOLDOWN_HOURS", 4))


def generate_scan_alerts(run):
    """Alerts for a completed scan. Returns the notifications actually created."""
    if run.user is None or run.status != "completed":
        return []
    cfg, created = _config(), []
    for result in run.results.select_related("instrument", "decision"):
        for rule in (_opportunity, _change, _volatility):
            notification = rule(run, result, cfg)
            if notification:
                created.append(notification)
    return created


def alert_scan_failed(run):
    return notify(run.user, "scan", "The market scan failed",
                  (run.error or "No details.") + " Check the worker terminal and that Redis is running.",
                  {"scan_run_id": run.id, "link": "/market-scanner/"}, severity="critical",
                  dedupe_key="scan_failed", cooldown_hours=2)


def alert_model_retired(user, version):
    return notify(user, "model", f"Model #{version.id} ({version.algorithm}, {version.side}) was retired",
                  version.reason + " It no longer contributes to decisions.",
                  {"model_id": version.id}, severity="warning", dedupe_key=f"model:{version.id}")