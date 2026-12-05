from dataclasses import dataclass, replace
from datetime import datetime, timezone

from market_data.constants import TIMEFRAME_SECONDS, Timeframe

EVIDENCE_NOTE = (
    "Evidence score: how many rule-based checks agree. It is not a probability of success."
)


@dataclass(frozen=True)
class DecisionConfig:
    min_score: float = 0.70        # minimum evidence score for BUY / SELL
    min_rr: float = 1.5            # minimum reward-to-risk to the nearest obstacle
    target_rr: float = 2.0         # default take-profit distance, in multiples of risk
    atr_stop_mult: float = 1.5     # fallback stop distance, in ATRs
    min_candles: int = 100
    min_timeframes: int = 3
    stale_after_candles: int = 3


def _label(score):
    return "high" if score >= 0.85 else "medium" if score >= 0.70 else "low"


def _criterion(name, weight, value, note):
    result = "pass" if value >= 1 else "fail" if value <= 0 else "partial"
    return {"name": name, "weight": weight, "value": value, "result": result, "note": note}


def _criteria(d, evidence):
    overall = evidence["mtf"]["overall"]
    analysis = evidence["analysis"]
    structure = evidence["structure"]
    sig, ind = analysis["signals"], analysis["indicators"]
    out, not_assessed = [], []

    ratio = overall.get("agreement_ratio") or 0
    out.append(_criterion(
        "timeframe_agreement", 2, 1.0 if ratio >= 0.75 else 0.5 if ratio >= 0.5 else 0.0,
        f"{ratio:.0%} of timeframes agree with the {d} bias"))

    relationship = overall.get("relationship")
    value = {"lower_confirms_higher": 1.0, "lower_neutral": 0.5,
             "higher_neutral": 0.5, "lower_opposes_higher": 0.0}.get(relationship, 0.5)
    out.append(_criterion("lower_timeframe_alignment", 2, value,
                          (relationship or "unknown").replace("_", " ")))

    s_trend = structure.get("trend")
    out.append(_criterion("trade_timeframe_structure", 2, 1.0 if s_trend == d else 0.0,
                          f"structure trend is {s_trend or 'undetermined'}"))

    ema = sig.get("trend")
    out.append(_criterion("trade_timeframe_trend", 1,
                          1.0 if ema == d else 0.5 if ema == "neutral" else 0.0,
                          f"EMA trend is {ema or 'unavailable'}"))

    macd = sig.get("macd_state")
    momentum = 1.0 if macd == d else 0.5 if macd == "neutral" else 0.0
    note = f"MACD is {macd or 'unavailable'}"
    rsi = ind.get("rsi_14")
    if rsi is not None and ((d == "bullish" and rsi >= 70) or (d == "bearish" and rsi <= 30)):
        momentum = 0.0
        note += f"; RSI {rsi:.0f} is stretched against the trade"
    out.append(_criterion("momentum", 1.5, momentum, note))

    adx = sig.get("adx_state")
    out.append(_criterion("trend_strength", 1, {"trending": 1.0, "developing": 0.5}.get(adx, 0.0),
                          f"ADX state is {adx or 'unavailable'}"))

    regime = analysis["volatility"].get("regime")
    out.append(_criterion("volatility", 1,
                          0.0 if regime == "high" else 0.5 if regime is None else 1.0,
                          f"volatility regime is {regime or 'unavailable'}"))

    volume = analysis["volume"]
    if volume.get("available"):
        opposing = "bearish_divergence" if d == "bullish" else "bullish_divergence"
        if volume.get("price_vs_obv") == opposing:
            value, note = 0.0, f"{opposing.replace('_', ' ')} between price and OBV"
        elif volume.get("state") == "low":
            value, note = 0.5, "volume is low"
        else:
            value, note = 1.0, f"volume is {volume.get('state') or 'normal'}"
        out.append(_criterion("volume", 1, value, note))
    else:
        not_assessed.append("volume (not provided by this data source)")

    estimate = (evidence.get("model_estimate") or {}).get("long" if d == "bullish" else "short")
    if estimate:
        p, threshold, base = estimate["probability"], estimate["threshold"], estimate["base_rate"]
        value = 1.0 if p >= threshold else 0.5 if p >= (base + threshold) / 2 else 0.0
        out.append(_criterion(
            "model_estimate", 1.5, value,
            f"validated model #{estimate['model_id']} ({estimate['algorithm']}) puts the chance of the target "
            f"before the stop at {p:.1%} (threshold {threshold:.0%}, base rate {base:.1%})"))
    else:
       
        not_assessed.append("machine-learning estimate (no validated model for this instrument and direction)")

    view = evidence.get("strategy_view")
    if view:
        side = "long" if d == "bullish" else "short"
        firing = [s for s in view["setups"] if s["side"] == side and s["fits_regime"]]
        proven = [s for s in firing if s["validated"]]
        if proven:
            out.append(_criterion(
                "strategy_fit", 1.0, 1.0,
                f"validated strategy {proven[0]['name']} ({proven[0]['variant']}) is active in a {view['regime']} regime"))
        elif firing:
            not_assessed.append(f"strategy fit: {firing[0]['name']} is active but unvalidated, so it carries no weight")

    return out, not_assessed


def _trade_plan(d, price, atr, structure, config):
    s = 1 if d == "bullish" else -1
    risk_distance = atr * config.atr_stop_mult
    stop, stop_basis = price - s * risk_distance, "atr"

    swing = structure.get("last_swing_low" if s == 1 else "last_swing_high")
    if swing is not None:
        gap = s * (price - swing["price"])  # distance back to the swing, on the protective side
        if 0.5 * atr <= gap <= 3 * atr:
            stop, stop_basis = swing["price"] - s * 0.25 * atr, "swing"

    risk = abs(price - stop)
    target, target_basis = price + s * config.target_rr * risk, "target_rr"
    obstacle = structure["support_resistance"].get("nearest_resistance" if s == 1 else "nearest_support")
    if obstacle is not None:
        level = obstacle["level"]
        if s * (level - price) > 0 and s * (level - target) < 0:  # level sits before the target
            target, target_basis = level - s * 0.1 * atr, "nearest_level"

    return {
        "entry": round(price, 8),
        "stop_loss": round(stop, 8),
        "take_profit": round(target, 8),
        "risk_reward": round(s * (target - price) / risk, 3),
        "stop_basis": stop_basis,
        "target_basis": target_basis,
    }


def _explain(action, symbol, tf, direction, score, plan, blockers, held, criteria):
    if action == "NO TRADE":
        return f"NO TRADE on {symbol} ({tf}): " + " ".join(blockers)

    strong = [c["name"].replace("_", " ") for c in criteria if c["result"] == "pass"]
    weak = [c["name"].replace("_", " ") for c in criteria if c["result"] != "pass"]
    if action == "HOLD":
        text = f"HOLD on {symbol} ({tf}): the evidence leans {direction} (score {score:.2f}), but " + " ".join(held)
    else:
        text = (f"{action} setup on {symbol} ({tf}), evidence score {score:.2f}. "
                f"Entry about {plan['entry']}, stop {plan['stop_loss']}, target {plan['take_profit']} "
                f"(reward-to-risk {plan['risk_reward']:.2f}).")
    if strong:
        text += " Supported by: " + ", ".join(strong) + "."
    if weak:
        text += " Weaker points: " + ", ".join(weak) + "."
    return text + " This is a rule-based assessment, not a prediction."


def decide(evidence, config=None, now=None):
    config = config or DecisionConfig()
    now = now or datetime.now(timezone.utc)

    market_view = evidence.get("market_view")
    if market_view:
        overrides = market_view.get("config_overrides", {})
        changes = {}
        if "atr_stop_mult" in overrides:
            changes["atr_stop_mult"] = overrides["atr_stop_mult"]
        if "min_rr" in overrides:
            changes["min_rr"] = max(config.min_rr, overrides["min_rr"])  # markets may only be stricter
        if changes:
            config = replace(config, **changes)

    mtf, analysis, structure = evidence["mtf"], evidence["analysis"], evidence["structure"]
    overall = mtf["overall"]
    meta, ind = analysis["meta"], analysis["indicators"]
    tf, symbol = evidence["trade_timeframe"], evidence["instrument"]
    price, atr = ind.get("close"), ind.get("atr_14")

    blockers, warnings = [], []
    not_assessed = ["news and economic events (module not built yet)"]

    if market_view:
        blockers.extend(market_view["blockers"])
        warnings.extend(market_view["warnings"])

        not_assessed.extend(market_view["not_assessed"])
    data_types = {meta["data_type"]} | {s["data_type"] for s in mtf["timeframes"]}
    if "sample" in data_types:
        blockers.append("Sample (mock) data cannot support a decision.")
    if evidence.get("feed") == "delayed":
        warnings.append("The price feed is delayed, so the entry price may be stale.")
    if meta["candles"] < config.min_candles:
        blockers.append(f"Only {meta['candles']} candles available; at least {config.min_candles} are needed.")
    if atr is None:
        blockers.append("ATR is unavailable, so a stop-loss cannot be placed.")
    with_evidence = [s for s in mtf["timeframes"] if s["bias"] is not None]
    if len(with_evidence) < config.min_timeframes:
        blockers.append(f"Only {len(with_evidence)} timeframes have usable evidence; "
                        f"at least {config.min_timeframes} are needed.")

    tf_seconds = TIMEFRAME_SECONDS[Timeframe(tf)]
    last_open = datetime.fromisoformat(meta["last_timestamp"])
    age = (now - last_open).total_seconds() - tf_seconds  # time since the candle closed
    if age > config.stale_after_candles * tf_seconds and not (market_view and market_view["blockers"]):
        blockers.append(f"The latest closed candle is {age / 3600:.1f} hours old; "
                        "the market may be closed or the data is stale.")

    direction = overall.get("bias") if overall.get("bias") in ("bullish", "bearish") else None
    if direction is None:
        blockers.append("No directional bias across the timeframes.")

    criteria, held, plan, score = [], [], None, None
    if not blockers:
        criteria, extra = _criteria(direction, evidence)
        not_assessed += extra
        score = sum(c["weight"] * c["value"] for c in criteria) / sum(c["weight"] for c in criteria)
        candidate = _trade_plan(direction, price, atr, structure, config)

        if score < config.min_score:
            held.append(f"The evidence score {score:.2f} is below the minimum {config.min_score:.2f}.")
        if overall.get("relationship") == "lower_opposes_higher":
            held.append("The lower timeframes oppose the higher-timeframe bias; wait for them to realign.")
        if candidate["risk_reward"] < config.min_rr:
            held.append(f"Reward-to-risk to the nearest level is {candidate['risk_reward']:.2f}, "
                        f"below the minimum {config.min_rr:.1f}.")
        if not held:
            plan = candidate

    action = "NO TRADE" if blockers else "HOLD" if held else ("BUY" if direction == "bullish" else "SELL")

    return {
        "action": action,
        "instrument": symbol,
        "market": evidence["market"],
        "trade_timeframe": tf,
        "price": price,
                "thresholds": {"min_score": config.min_score, "min_rr": config.min_rr,
                       "target_rr": config.target_rr, "atr_stop_mult": config.atr_stop_mult},
        "bias": direction,
        "evidence": {
            "score": None if score is None else round(score, 3),
            "label": None if score is None else _label(score),
            "note": EVIDENCE_NOTE,
        },
        "trade_plan": plan,
        "checklist": criteria,
        "blockers": blockers,
        "held_back_by": held,
        "warnings": warnings,
        "not_assessed": not_assessed,
        "context": {
            "alignment": overall.get("alignment"),
            "relationship": overall.get("relationship"),
            "summary": overall.get("summary"),
            "timeframes": [{"timeframe": s["timeframe"], "bias": s["bias"], "score": s["score"]}
                           for s in mtf["timeframes"]],
        },


            "market_context": (
            {"name": market_view["name"], "facts": market_view["facts"], "notes": market_view["notes"]}
            if market_view else None
        ),

        "data": {
            "source": meta["source"],
            "data_type": meta["data_type"],
            "feed": evidence.get("feed"),
            "last_candle": meta["last_timestamp"],
        },
        "explanation": _explain(action, symbol, tf, direction, score, plan, blockers, held, criteria),
    }