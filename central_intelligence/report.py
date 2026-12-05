from .decision import DecisionConfig


SECTION_TITLES = {
    "trend": "Trend and timeframes",
    "momentum": "Momentum and strength",
    "structure": "Structure and levels",
    "conditions": "Volatility and volume",
    "model": "Model estimate",
    "strategy": "Strategy and regime",
    "market": "Market context",
    "data": "Data quality",
}



CAVEATS = [
    "This is a rule-based assessment, not a prediction. The evidence score is not a probability of success.",
    "These rules have not been backtested yet (Phase 13), so there is no measured track record.",
    "Machine-learning estimates appear only when a validated model exists. Validation does not guarantee future performance.",
    "News and economic events are not assessed yet.",
]


def _words(value):
    return str(value).replace("_", " ") if value else None


def _dir_stance(value, direction):
    """Does a bullish/bearish reading support or oppose the decision direction?"""
    if direction is None:
        return "info"
    if value == direction:
        return "supports"
    if value in ("bullish", "bearish"):
        return "opposes"
    return "neutral"


def _blocker_action(text):
    t = text.lower()
    if "risk engine rejected" in text.lower():
        return "Fix the risk condition named above, or review your limits on the Risk Management page, then analyse again."
    if "sample" in t:
        return "Use a real data provider for this market. Mock data is for testing only."
    if any(k in t for k in ("not in its regular session", "market is closed", "cash session is not open")):
        return "Wait until the market is open and a fresh candle has closed."
    if "stale" in t:
        return "Wait for fresh data (the market may be closed)."
    if "directional bias" in t:
        return "Wait for the timeframes to agree on a direction (a weighted score of at least 0.4 either way)."
    if "atr" in t:
        return "More price history is needed before a stop-loss can be placed."
    if "candles available" in t or "usable evidence" in t:
        return "More data is needed: more candles, or more timeframes with usable evidence."
    return f"Resolve: {text}"


def _level_item(add, kind, info, price, atr, direction):
    if not info:
        return
    value = f"{info['level']}, {info['touches']} touches"
    stance = "info"
    if price is not None and atr:
        distance = abs(info["level"] - price) / atr
        value += f", {distance:.1f} ATR away"
        obstacle = (direction == "bullish" and kind == "resistance") or \
                   (direction == "bearish" and kind == "support")
        if direction is not None and obstacle:
            stance = "caution" if distance <= 2 else "neutral"
    add("structure", f"Nearest {kind}", value, stance)


def build_report(decision, evidence):
    d = decision.get("bias")
    analysis = evidence.get("analysis", {})
    structure = evidence.get("structure", {})
    mtf = evidence.get("mtf", {})
    sig, ind = analysis.get("signals", {}), analysis.get("indicators", {})
    meta = analysis.get("meta", {})
    price, atr = ind.get("close"), ind.get("atr_14")

    sections = {key: [] for key in SECTION_TITLES}

    def add(section, label, value, stance):
        if value is None or value == "":
            return
        sections[section].append({"label": label, "value": str(value), "stance": stance})

    # --- trend and timeframes
    for s in mtf.get("timeframes", []):
        role = f" ({s['role']})" if s.get("role") else ""
        if s.get("bias") is None:
            add("trend", f"{s['timeframe']} timeframe{role}", "no usable evidence", "info")
        else:
            add("trend", f"{s['timeframe']} timeframe{role}",
                f"{s['bias']}, score {s['score']}", _dir_stance(s["bias"], d))
    overall = mtf.get("overall", {})
    add("trend", "Alignment", _words(overall.get("alignment")), "info")
    relationship = overall.get("relationship")
    add("trend", "Lower vs higher timeframes", _words(relationship),
        "supports" if relationship == "lower_confirms_higher" and d else
        "opposes" if relationship == "lower_opposes_higher" and d else "neutral")
    add("trend", "EMA trend (trade timeframe)", sig.get("trend"), _dir_stance(sig.get("trend"), d))

    # --- momentum and strength
    macd = sig.get("macd_state")
    if macd:
        cross = sig.get("macd_cross")
        add("momentum", "MACD", macd + (f", {_words(cross)}" if cross else ""), _dir_stance(macd, d))
    rsi = ind.get("rsi_14")
    if rsi is not None:
        stretched = (d == "bullish" and rsi >= 70) or (d == "bearish" and rsi <= 30)
        add("momentum", "RSI (14)", f"{rsi:.1f} ({sig.get('rsi_state')})", "caution" if stretched else "neutral")
    stoch = ind.get("stochastic") or {}
    if stoch.get("k") is not None:
        state = sig.get("stochastic_state")
        stretched = (d == "bullish" and state == "overbought") or (d == "bearish" and state == "oversold")
        add("momentum", "Stochastic", f"%K {stoch['k']:.1f} ({state})", "caution" if stretched else "neutral")
    adx = (ind.get("adx") or {}).get("adx")
    if adx is not None:
        state = sig.get("adx_state")
        if state == "trending":
            stance = "supports" if d else "info"
        elif state == "ranging":
            stance = "caution"
        else:
            stance = "neutral"
        add("momentum", "ADX (14)", f"{adx:.1f} ({state})", stance)
    add("momentum", "Directional movement (DI)", sig.get("di_direction"), _dir_stance(sig.get("di_direction"), d))
    cloud = sig.get("ichimoku_cloud_position")
    if cloud:
        add("momentum", "Ichimoku cloud", f"price {cloud} the cloud",
            _dir_stance({"above": "bullish", "below": "bearish"}.get(cloud), d))

    # --- structure and levels
    add("structure", "Structure trend", structure.get("trend"), _dir_stance(structure.get("trend"), d))
    event = structure.get("last_event")
    if event:
        add("structure", "Last structure break",
            f"{event['type']} {event['direction']}, {event['bars_ago']} candle(s) ago",
            _dir_stance(event["direction"], d))
    swings = structure.get("swing_structure") or {}
    if swings.get("highs") or swings.get("lows"):
        pair = (swings.get("highs"), swings.get("lows"))
        stance = _dir_stance("bullish" if pair == ("HH", "HL") else "bearish" if pair == ("LH", "LL") else None, d)
        add("structure", "Swing structure", f"{swings.get('highs') or '--'} / {swings.get('lows') or '--'}", stance)
    sr = structure.get("support_resistance") or {}
    _level_item(add, "support", sr.get("nearest_support"), price, atr, d)
    _level_item(add, "resistance", sr.get("nearest_resistance"), price, atr, d)
    gaps = structure.get("fair_value_gaps") or []
    if gaps:
        add("structure", "Unfilled fair value gaps",
            f"{len(gaps)}, latest {gaps[0]['direction']} {gaps[0]['bottom']} to {gaps[0]['top']}", "info")
    zones = structure.get("zones") or []
    if zones:
        add("structure", "Supply / demand zones",
            f"{len(zones)}, latest {zones[0]['kind']} {zones[0]['bottom']} to {zones[0]['top']} ({zones[0]['status']})", "info")
    for pool in (structure.get("liquidity") or [])[:2]:
        add("structure", "Liquidity", f"{_words(pool['type'])} at {pool['level']}" +
            (" (swept)" if pool["swept"] else ""), "info")

    # --- volatility and volume
    vol = analysis.get("volatility") or {}
    if vol.get("regime"):
        add("conditions", "Volatility regime", f"{vol['regime']} (ATR {vol.get('atr_ratio')}x normal)",
            "caution" if vol["regime"] == "high" else "neutral")
    if vol.get("squeeze"):
        add("conditions", "Bollinger squeeze", "bands narrower than 80% of recent history", "info")
    volume = analysis.get("volume") or {}
    if volume.get("available"):
        opposing = "bearish_divergence" if d == "bullish" else "bullish_divergence"
        divergence = volume.get("price_vs_obv")
        if d and divergence == opposing:
            stance = "opposes"
        elif d and divergence == "confirming":
            stance = "supports"
        elif volume.get("state") == "low":
            stance = "caution"
        else:
            stance = "neutral"
        parts = [f"{volume['state']} volume" if volume.get("state") else None,
                 f"OBV {volume['obv_trend']}" if volume.get("obv_trend") else None,
                 _words(divergence)]
        add("conditions", "Volume", ", ".join(p for p in parts if p), stance)
    elif volume:
        add("conditions", "Volume", "not provided by this data source", "info")

    estimate = (evidence.get("model_estimate") or {}).get("long" if d == "bullish" else "short") if d else None
    if estimate:
        add("model", f"Validated model #{estimate['model_id']} ({estimate['algorithm']})",
            f"{estimate['probability']:.1%} chance of the target before the stop "
            f"(threshold {estimate['threshold']:.0%}, base rate {estimate['base_rate']:.1%})",
            "supports" if estimate["probability"] >= estimate["threshold"] else "caution")

    sview = evidence.get("strategy_view")
    if sview:
        m = sview.get("metrics") or {}
        detail = (f" (ADX {m['adx']}, ATR ratio {m['atr_ratio']}, band-width percentile {m['bw_pct']})"
                  if all(m.get(k) is not None for k in ("adx", "atr_ratio", "bw_pct")) else "")
        add("strategy", "Market regime", sview["regime"] + detail, "info")
        add("strategy", "Strategies suited to this regime", ", ".join(sview.get("suited", [])) or "none", "info")
        for setup in sview.get("setups", []):
            label = f"{setup['name']} ({setup['variant']}) fires {setup['side']}"
            if not setup["fits_regime"]:
                add("strategy", label, "active, but not suited to this regime", "caution")
            elif not setup["validated"]:
                add("strategy", label, "active but unvalidated: no proven edge, so it carries no weight", "info")
            else:
                add("strategy", label, "active and validated",
                    _dir_stance("bullish" if setup["side"] == "long" else "bearish", d))








    # --- market context
    view = evidence.get("market_view")
    if view:
        if view.get("facts"):
            facts = "; ".join(
                f"{_words(k)}: {', '.join(map(str, v)) or 'none'}" if isinstance(v, list) else f"{_words(k)}: {v}"
                for k, v in view["facts"].items())
            add("market", f"{view['name'].title()} facts", facts, "info")
        for note in view.get("notes", []):
            add("market", "Note", note, "info")
        for warning in view.get("warnings", []):
            add("market", "Warning", warning, "caution")
        for blocker in view.get("blockers", []):
            add("market", "Blocker", blocker, "opposes")

    # --- data quality
    data_type, feed = meta.get("data_type"), evidence.get("feed")
    stance = "opposes" if data_type == "sample" else "caution" if feed == "delayed" else "info"
    add("data", "Source", f"{meta.get('source')} ({data_type} candles, {feed} feed)", stance)
    add("data", "Candles used", meta.get("candles"), "info")
    add("data", "Last closed candle", meta.get("last_timestamp"), "info")
    quality = meta.get("data_quality")
    if quality:
        add("data", "Data quality", f"{quality['issues']} issues, {quality['gaps']} gaps",
            "caution" if quality["issues"] else "info")

    # --- key drivers from the weighted checklist
    checklist = decision.get("checklist", [])
    passed = sorted((c for c in checklist if c["result"] == "pass"), key=lambda c: -c["weight"])
    failed = sorted((c for c in checklist if c["result"] != "pass"), key=lambda c: (-c["weight"], c["value"]))
    drivers_for = [{"name": _words(c["name"]), "detail": c["note"]} for c in passed[:3]]
    concerns = [{"name": _words(c["name"]), "detail": c["note"]} for c in failed[:3]]
    concerns += [{"name": "warning", "detail": w} for w in decision.get("warnings", [])]

    # --- what would change the decision
    thresholds = decision.get("thresholds") or {}
    defaults = DecisionConfig()
    min_score = thresholds.get("min_score", defaults.min_score)
    min_rr = thresholds.get("min_rr", defaults.min_rr)
    action = decision["action"]
    would_change, invalidation = [], []

    if action == "NO TRADE":
        would_change = [_blocker_action(b) for b in decision.get("blockers", [])]
    elif action == "HOLD":
        score = decision["evidence"]["score"]
        for reason in decision.get("held_back_by", []):
            low = reason.lower()
            if "evidence score" in low:
                gaps_text = "; ".join(f"{_words(c['name'])} ({c['note']})" for c in failed[:3])
                would_change.append(
                    f"The evidence score must reach {min_score:.2f} (now {score:.2f}). Biggest gaps: {gaps_text}.")
            elif "lower timeframes" in low:
                would_change.append("Wait for the lower timeframes to realign with the higher-timeframe bias.")
            elif "reward-to-risk" in low:
                would_change.append(
                    f"Wait for reward-to-risk to the nearest level to reach {min_rr:.1f}: either price pulls "
                    "back toward a better entry, or the blocking level breaks.")
            else:
                would_change.append(reason)
    else:
        plan = decision["trade_plan"]
        would_change.append("The setup is ready under the current rules. See the trade plan.")
        invalidation.append(f"Price closes beyond the stop-loss at {plan['stop_loss']}.")
        swing = structure.get("last_swing_low" if d == "bullish" else "last_swing_high")
        if swing:
            kind = "low" if d == "bullish" else "high"
            invalidation.append(f"A break of the last swing {kind} at {swing['price']} on the trade timeframe "
                                "(a change of character against the trade).")
        invalidation.append("The higher-timeframe bias flips, or the lower timeframes turn against it.")

    
    risk = decision.get("risk") or {}
    risk_lines = []
    if risk:
        risk_lines.append(f"Profile {risk['profile']}: up to {risk['max_risk_per_trade_pct']}% of the account per trade.")
        sizing = risk.get("sizing")
        if sizing:
            size = (f"{sizing['lots']} lots ({sizing['units']:,.0f} units)" if sizing["lots"] is not None
                    else f"{sizing['units']:,.4f} units")
            risk_lines.append(f"Position size: {size}, risking {sizing['risk_amount']:,.2f} "
                              f"({sizing['risk_pct']:.2f}% of equity), notional {sizing['notional']:,.2f}, "
                              f"leverage {sizing['leverage']:.1f}x.")
        for note in risk.get("notes", []):
            risk_lines.append(note)
        for reason in risk.get("reasons", []):
            risk_lines.append(f"Rejected by the risk engine: {reason}")
        if risk.get("stop_distance_pct") is not None:
            risk_lines.append(f"Stop distance is {risk['stop_distance_pct']}% of the entry price.")
        risk_lines.append("Execution is disabled: this is advisory only.")
        
    caveats = list(CAVEATS)
    if feed == "delayed":
        caveats.append("The price feed is delayed, so the entry price may differ from the live market.")
    if data_type == "sample":
        caveats.append("This used sample data, which is for testing only.")

    ordered = [{"key": k, "title": SECTION_TITLES[k], "items": v} for k, v in sections.items() if v]
    counts = {"supports": 0, "opposes": 0, "caution": 0, "neutral": 0, "info": 0}
    for section in ordered:
        for item in section["items"]:
            counts[item["stance"]] += 1

    evidence_info = decision["evidence"]
    subheadline = (f"Evidence score {evidence_info['score']:.2f} ({evidence_info['label']}); bias {d}."
                   if evidence_info["score"] is not None
                   else "No evidence score: the analysis was blocked before scoring.")

    return {
        "headline": f"{action} {decision['instrument']} on {decision['trade_timeframe']}",
        "subheadline": subheadline,
        "summary": decision["explanation"],
        "key_drivers_for": drivers_for,
        "key_concerns": concerns,
        "sections": ordered,
        "triggers": {"would_change": would_change, "invalidation": invalidation},
        "risk": risk_lines,
        "not_assessed": decision.get("not_assessed", []),
        "caveats": caveats,
        "counts": counts,
    }


def render_text(report):
    lines = [report["headline"], report["subheadline"], "", report["summary"], ""]

    def block(title, items):
        if items:
            lines.append(f"{title}:")
            lines.extend(f"  - {item}" for item in items)
            lines.append("")

    block("Supports", [f"{x['name']}: {x['detail']}" for x in report["key_drivers_for"]])
    block("Concerns", [f"{x['name']}: {x['detail']}" for x in report["key_concerns"]])
    block("What would change this", report["triggers"]["would_change"])
    block("Invalidated by", report["triggers"]["invalidation"])
    for section in report["sections"]:
        block(section["title"], [f"{i['label']}: {i['value']} [{i['stance']}]" for i in section["items"]])
    block("Risk", report["risk"])
    block("Not assessed", report["not_assessed"])
    block("Caveats", report["caveats"])
    return "\n".join(lines).strip()