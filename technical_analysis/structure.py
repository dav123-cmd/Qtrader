import numpy as np
import pandas as pd

from . import indicators as ind

DEFAULT_STRENGTH = 3


# ---------- swing points ----------

def _swing(df, kind, i, price, strength):
    return {
        "type": kind,
        "index": i,
        "time": df.index[i].isoformat(),
        "price": round(float(price), 8),
        "confirmed_at": i + strength,  # only known `strength` candles later
    }


def find_swings(df, strength=DEFAULT_STRENGTH):
    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    swings = []
    for i in range(strength, len(df) - strength):
        if highs[i] > highs[i - strength:i].max() and highs[i] >= highs[i + 1:i + 1 + strength].max():
            swings.append(_swing(df, "high", i, highs[i], strength))
        if lows[i] < lows[i - strength:i].min() and lows[i] <= lows[i + 1:i + 1 + strength].min():
            swings.append(_swing(df, "low", i, lows[i], strength))
    return swings


def swing_labels(swings):
    """Compare the last two swing highs (HH/LH) and the last two swing lows (HL/LL)."""
    def compare(kind, higher, lower):
        prices = [s["price"] for s in swings if s["type"] == kind][-2:]
        if len(prices) < 2:
            return None
        if prices[1] > prices[0]:
            return higher
        if prices[1] < prices[0]:
            return lower
        return "equal"

    return {"highs": compare("high", "HH", "LH"), "lows": compare("low", "HL", "LL")}


# ---------- BOS / CHoCH ----------

def _event(df, kind, direction, bar, swing):
    return {
        "type": kind,
        "direction": direction,
        "bar": bar,
        "time": df.index[bar].isoformat(),
        "level": swing["price"],
        "level_time": swing["time"],
        "level_index": swing["index"],
    }


def detect_structure(df, swings):
    closes = df["close"].to_numpy(dtype=float)
    confirmed = {}
    for s in swings:
        confirmed.setdefault(s["confirmed_at"], []).append(s)

    events, trend = [], None
    active_high = active_low = None
    for t in range(len(df)):
        for s in confirmed.get(t, []):
            if s["type"] == "high":
                active_high = s
            else:
                active_low = s

        close = closes[t]
        if active_high is not None and close > active_high["price"]:
            kind = "BOS" if trend in (None, "bullish") else "CHoCH"
            events.append(_event(df, kind, "bullish", t, active_high))
            trend, active_high = "bullish", None
        elif active_low is not None and close < active_low["price"]:
            kind = "BOS" if trend in (None, "bearish") else "CHoCH"
            events.append(_event(df, kind, "bearish", t, active_low))
            trend, active_low = "bearish", None
    return trend, events


# ---------- support / resistance and liquidity ----------

def _cluster(swings, tolerance):
    clusters, current = [], []
    for s in sorted(swings, key=lambda s: s["price"]):
        if current and s["price"] - np.mean([x["price"] for x in current]) > tolerance:
            clusters.append(current)
            current = []
        current.append(s)
    if current:
        clusters.append(current)
    return clusters


def support_resistance(swings, price, tolerance, min_touches=2, max_levels=6):
    levels = []
    for cluster in _cluster(swings, tolerance):
        if len(cluster) < min_touches:
            continue
        level = float(np.mean([s["price"] for s in cluster]))
        levels.append({
            "level": round(level, 8),
            "touches": len(cluster),
            "last_touch_time": max(s["time"] for s in cluster),
            "kind": "support" if level < price else "resistance",
        })
    levels.sort(key=lambda l: abs(l["level"] - price))
    return {
        "levels": levels[:max_levels],
        "nearest_support": next((l for l in levels if l["kind"] == "support"), None),
        "nearest_resistance": next((l for l in levels if l["kind"] == "resistance"), None),
    }


def equal_levels(df, swings, tolerance, min_touches=2, max_results=4):
    """Equal highs / equal lows: clusters of swings where stop orders tend to rest."""
    out = []
    for kind, label in (("high", "equal_highs"), ("low", "equal_lows")):
        group = [s for s in swings if s["type"] == kind]
        for cluster in _cluster(group, tolerance):
            if len(cluster) < min_touches:
                continue
            prices = [s["price"] for s in cluster]
            last_index = max(s["index"] for s in cluster)
            swept = False
            if last_index + 1 < len(df):
                if kind == "high":
                    swept = bool(df["high"].iloc[last_index + 1:].max() > max(prices))
                else:
                    swept = bool(df["low"].iloc[last_index + 1:].min() < min(prices))
            out.append({
                "type": label,
                "level": round(float(np.mean(prices)), 8),
                "touches": len(cluster),
                "swept": swept,
                "last_touch_time": max(s["time"] for s in cluster),
            })
    out.sort(key=lambda x: x["last_touch_time"], reverse=True)
    return out[:max_results]


# ---------- fair value gaps ----------

def find_fvgs(df, min_size, max_results=5):
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    out = []
    for i in range(2, len(df)):
        if low[i] > high[i - 2] and low[i] - high[i - 2] >= min_size:
            direction, bottom, top = "bullish", high[i - 2], low[i]
            later = low[i + 1:]
            if later.size and later.min() <= bottom:
                continue  # fully filled
            status = "partially_filled" if later.size and later.min() < top else "open"
        elif high[i] < low[i - 2] and low[i - 2] - high[i] >= min_size:
            direction, bottom, top = "bearish", high[i], low[i - 2]
            later = high[i + 1:]
            if later.size and later.max() >= top:
                continue  # fully filled
            status = "partially_filled" if later.size and later.max() > bottom else "open"
        else:
            continue
        out.append({
            "direction": direction,
            "bottom": round(float(bottom), 8),
            "top": round(float(top), 8),
            "size": round(float(top - bottom), 8),
            "status": status,
            "time": df.index[i - 1].isoformat(),  # the middle (displacement) candle
        })
    return out[-max_results:][::-1]  # most recent first


# ---------- supply / demand zones ----------

def _find_base(start, back, predicate):
    for k in range(start, max(-1, start - back - 1), -1):
        if predicate(k):
            return k
    return None


def find_zones(df, events, max_per_side=3, lookback_candles=5):
    opens = df["open"].to_numpy(dtype=float)
    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    closes = df["close"].to_numpy(dtype=float)

    zones = []
    for ev in events:
        t, li = ev["bar"], ev["level_index"]
        if ev["direction"] == "bullish":
            pivot = li + int(np.argmin(lows[li:t + 1]))
            base = _find_base(pivot, lookback_candles, lambda k: closes[k] < opens[k])
            kind = "demand"
        else:
            pivot = li + int(np.argmax(highs[li:t + 1]))
            base = _find_base(pivot, lookback_candles, lambda k: closes[k] > opens[k])
            kind = "supply"
        if base is None:
            continue

        bottom, top = float(lows[base]), float(highs[base])
        if kind == "demand":
            if (closes[t + 1:] < bottom).any():
                continue  # closed through the zone: no longer valid
            status = "tested" if (lows[t + 1:] <= top).any() else "fresh"
        else:
            if (closes[t + 1:] > top).any():
                continue
            status = "tested" if (highs[t + 1:] >= bottom).any() else "fresh"

        zones.append({
            "kind": kind,
            "bottom": round(bottom, 8),
            "top": round(top, 8),
            "status": status,
            "time": df.index[base].isoformat(),
            "created_by": ev["type"],
            "event_time": ev["time"],
        })

    result = []
    for kind in ("demand", "supply"):
        result.extend([z for z in zones if z["kind"] == kind][-max_per_side:])
    result.sort(key=lambda z: z["event_time"], reverse=True)
    return result


# ---------- everything together ----------

def _public_event(event, n):
    return {
        "type": event["type"],
        "direction": event["direction"],
        "time": event["time"],
        "level": event["level"],
        "level_time": event["level_time"],
        "bars_ago": n - 1 - event["bar"],
    }


def _last_swing(swings, kind):
    for s in reversed(swings):
        if s["type"] == kind:
            return {"price": s["price"], "time": s["time"]}
    return None


def analyze_structure(df, strength=DEFAULT_STRENGTH):
    n = len(df)
    if n == 0:
        raise ValueError("No candles to analyse")

    price = float(df["close"].iloc[-1])
    warnings = []
    atr_last = ind.atr(df["high"], df["low"], df["close"], 14).iloc[-1]
    if pd.isna(atr_last):
        atr_last = price * 0.002
        warnings.append("ATR unavailable; tolerances use 0.2% of price")
    atr_last = float(atr_last)
    if n < 30:
        warnings.append(f"only {n} candles; structure readings are unreliable")

    swings = find_swings(df, strength)
    if not swings:
        warnings.append("no confirmed swing points yet")
    trend, events = detect_structure(df, swings)

    return {
        "meta": {
            "candles": n,
            "strength": strength,
            "last_timestamp": df.index[-1].isoformat(),
            "atr": round(atr_last, 8),
            "warnings": warnings,
        },
        "trend": trend,
        "swing_structure": swing_labels(swings),
        "last_swing_high": _last_swing(swings, "high"),
        "last_swing_low": _last_swing(swings, "low"),
        "last_event": _public_event(events[-1], n) if events else None,
        "recent_events": [_public_event(e, n) for e in events[-5:]],
        "support_resistance": support_resistance(swings, price, tolerance=0.5 * atr_last),
        "fair_value_gaps": find_fvgs(df, min_size=0.25 * atr_last),
        "zones": find_zones(df, events),
        "liquidity": equal_levels(df, swings, tolerance=0.25 * atr_last),
    }