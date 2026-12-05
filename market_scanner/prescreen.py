from technical_analysis.engine import analyze_frame
from technical_analysis.structure import analyze_structure

# Reasoned defaults, not validated. The score decides where to spend analysis; it is not a signal.
WEIGHTS = {
    "trend_alignment": 0.25, "momentum": 0.20, "trend_strength": 0.15, "room": 0.15,
    "volatility": 0.10, "fresh_break": 0.10, "volume": 0.05,
}


def _bias(sig, structure):
    votes = [sig.get("trend"), structure.get("trend"), sig.get("macd_state"), sig.get("di_direction")]
    net = votes.count("bullish") - votes.count("bearish")
    return "bullish" if net >= 2 else "bearish" if net <= -2 else None


def _tags(analysis, structure, bias):
    sig = analysis["signals"]
    vol = analysis.get("volatility") or {}
    event = structure.get("last_event")
    range_ratio = vol.get("last_candle_range_ratio") or 0
    relative_volume = (analysis.get("volume") or {}).get("relative_volume") or 0

    tags = []
    if (bias and sig.get("adx_state") == "trending" and event and event["type"] == "BOS"
            and event["direction"] == bias and event["bars_ago"] <= 30):
        tags.append("trend_continuation")
    if event and event["type"] == "CHoCH" and event["bars_ago"] <= 10:
        tags.append("reversal")
    if vol.get("squeeze") and sig.get("bollinger_position") in ("above_upper", "below_lower"):
        tags.append("breakout")
    if sig.get("macd_cross") or sig.get("stochastic_cross"):
        tags.append("momentum")
    if vol.get("regime") == "high" or range_ratio >= 2.5:
        tags.append("volatility_spike")
    if range_ratio >= 4 or relative_volume >= 4:
        tags.append("anomaly")
    return tags


def score_candidate(analysis, structure):
    """Pure function: indicator and structure readings in, a 0-1 candidate score with its breakdown out."""
    sig, ind = analysis["signals"], analysis["indicators"]
    price, atr = ind.get("close"), ind.get("atr_14")
    bias = _bias(sig, structure)
    result = {"bias": bias, "score": 0.0, "components": {}, "tags": _tags(analysis, structure, bias),
              "price": price}
    if bias is None or not price or not atr:
        return result

    cloud = {"above": "bullish", "below": "bearish"}.get(sig.get("ichimoku_cloud_position"))
    stretched = (bias == "bullish" and "overbought" in (sig.get("rsi_state"), sig.get("stochastic_state"))) or \
                (bias == "bearish" and "oversold" in (sig.get("rsi_state"), sig.get("stochastic_state")))
    obstacle = (structure.get("support_resistance") or {}).get(
        "nearest_resistance" if bias == "bullish" else "nearest_support")
    event = structure.get("last_event")
    volume = analysis.get("volume") or {}

    values = {
        "trend_alignment": sum(1 for v in (sig.get("trend"), structure.get("trend"), cloud) if v == bias) / 3,
        "momentum": 0.5 * (sig.get("macd_state") == bias) + 0.25 * (sig.get("di_direction") == bias)
                    + (0.0 if stretched else 0.25),
        "trend_strength": {"trending": 1.0, "developing": 0.5}.get(sig.get("adx_state"), 0.0),
        "room": 1.0 if obstacle is None else min(1.0, abs(obstacle["level"] - price) / atr / 3),
        "volatility": {"normal": 1.0, "low": 0.7, "high": 0.2}.get((analysis.get("volatility") or {}).get("regime"), 0.5),
        "fresh_break": 0.0,
    }
    if event and event["direction"] == bias:
        values["fresh_break"] = 1.0 if event["bars_ago"] <= 10 else 0.5 if event["bars_ago"] <= 30 else 0.0
    if volume.get("available"):  # when unavailable, volume is left out and the weights are renormalised
        opposing = "bearish_divergence" if bias == "bullish" else "bullish_divergence"
        values["volume"] = 0.0 if volume.get("price_vs_obv") == opposing else 0.3 if volume.get("state") == "low" else 1.0

    total = sum(WEIGHTS[name] for name in values)
    result["score"] = round(sum(WEIGHTS[name] * value for name, value in values.items()) / total, 4)
    result["components"] = {name: {"value": round(value, 3), "weight": WEIGHTS[name]} for name, value in values.items()}
    return result


def prescreen_frame(frame):
    analysis = analyze_frame(frame, timeframe="1h")
    structure = analyze_structure(frame)
    result = score_candidate(analysis, structure)
    result["last_timestamp"] = analysis["meta"]["last_timestamp"]
    result["atr_pct"] = analysis["indicators"].get("atr_pct")
    return result