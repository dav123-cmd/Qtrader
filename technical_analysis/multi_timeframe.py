import math

from market_data.constants import TIMEFRAME_SECONDS, Timeframe

ROLES = {
    "1w": "long-term trend", "1d": "overall trend", "4h": "market structure",
    "1h": "setup", "30m": "setup", "15m": "entry timing",
    "5m": "entry timing", "1m": "entry timing",
}
BIAS_THRESHOLD = 0.4
_CLOUD_VOTE = {"above": "bullish", "below": "bearish", "inside": "neutral"}


def bias_from_score(score):
    if score is None:
        return None
    if score >= BIAS_THRESHOLD:
        return "bullish"
    if score <= -BIAS_THRESHOLD:
        return "bearish"
    return "neutral"


def timeframe_votes(analysis, structure):
    s = analysis["signals"]
    return {
        "ema_trend": s.get("trend"),
        "structure": structure.get("trend"),
        "macd": s.get("macd_state"),
        "ichimoku_cloud": _CLOUD_VOTE.get(s.get("ichimoku_cloud_position")),
        "di_direction": s.get("di_direction"),
    }


def summarize_timeframe(timeframe, analysis, structure):
    votes = timeframe_votes(analysis, structure)
    counted = [v for v in votes.values() if v is not None]
    bullish = counted.count("bullish")
    bearish = counted.count("bearish")
    score = round((bullish - bearish) / len(counted), 3) if counted else None
    event = structure.get("last_event")
    return {
        "timeframe": timeframe,
        "role": ROLES.get(timeframe),
        "bias": bias_from_score(score),
        "score": score,
        "votes": votes,
        "bullish_votes": bullish,
        "bearish_votes": bearish,
        "adx_state": analysis["signals"].get("adx_state"),
        "rsi_state": analysis["signals"].get("rsi_state"),
        "volatility_regime": analysis["volatility"].get("regime"),
        "structure_event": (
            {"type": event["type"], "direction": event["direction"], "bars_ago": event["bars_ago"]}
            if event else None
        ),
    }


def _seconds(timeframe):
    return TIMEFRAME_SECONDS[Timeframe(timeframe)]


def _weight(timeframe):
    return math.log2(_seconds(timeframe) / 60 + 1)  # longer timeframes count more


def _weighted_score(summaries):
    if not summaries:
        return None
    total = sum(_weight(s["timeframe"]) for s in summaries)
    return sum(_weight(s["timeframe"]) * s["score"] for s in summaries) / total


def _group(summaries):
    score = _weighted_score(summaries)
    if score is None:
        return None
    return {
        "bias": bias_from_score(score),
        "score": round(score, 3),
        "timeframes": [s["timeframe"] for s in summaries],
    }


def combine_timeframes(summaries):
    ordered = sorted(summaries, key=lambda s: _seconds(s["timeframe"]), reverse=True)
    scored = [s for s in ordered if s["score"] is not None]

    overall_score = _weighted_score(scored)
    overall_bias = bias_from_score(overall_score)
    biases = [s["bias"] for s in scored]

    if not biases:
        alignment = None
    elif all(b == "bullish" for b in biases):
        alignment = "aligned_bullish"
    elif all(b == "bearish" for b in biases):
        alignment = "aligned_bearish"
    elif all(b == "neutral" for b in biases):
        alignment = "neutral"
    elif "bullish" in biases and "bearish" in biases:
        alignment = "conflicted"
    else:
        alignment = "partial_bullish" if "bullish" in biases else "partial_bearish"

    conflicts = []
    for i, higher in enumerate(scored):
        for lower in scored[i + 1:]:
            if {higher["bias"], lower["bias"]} == {"bullish", "bearish"}:
                conflicts.append({
                    "higher": higher["timeframe"], "higher_bias": higher["bias"],
                    "lower": lower["timeframe"], "lower_bias": lower["bias"],
                })

    half = math.ceil(len(scored) / 2)
    higher_group, lower_group = _group(scored[:half]), _group(scored[half:])

    relationship = None
    if higher_group and lower_group:
        high_bias, low_bias = higher_group["bias"], lower_group["bias"]
        if high_bias == "neutral":
            relationship = "higher_neutral"
        elif low_bias == high_bias:
            relationship = "lower_confirms_higher"
        elif low_bias == "neutral":
            relationship = "lower_neutral"
        else:
            relationship = "lower_opposes_higher"

    agreement = None
    if overall_bias in ("bullish", "bearish") and scored:
        agreement = round(sum(1 for b in biases if b == overall_bias) / len(scored), 3)

    summary = (
        f"{biases.count('bullish')} bullish, {biases.count('bearish')} bearish, "
        f"{biases.count('neutral')} neutral across {len(scored)} timeframes."
    )
    if conflicts:
        pairs = ", ".join(f"{c['higher']} vs {c['lower']}" for c in conflicts)
        summary += f" Conflicts: {pairs}."

    return {
        "timeframes": ordered,
        "overall": {
            "bias": overall_bias,
            "score": None if overall_score is None else round(overall_score, 3),
            "alignment": alignment,
            "agreement_ratio": agreement,
            "relationship": relationship,
            "higher_timeframes": higher_group,
            "lower_timeframes": lower_group,
            "conflicts": conflicts,
            "summary": summary,
        },
    }