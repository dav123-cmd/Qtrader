from . import indicators as ind


def volume_analysis(df, window=20, lookback=20):
    volume = df["volume"]
    if len(df) < 2 or float(volume.sum()) == 0:
        return {"available": False, "note": "no volume data from this source"}

    out = {
        "available": True,
        "relative_volume": None,
        "state": None,
        "obv_trend": None,
        "price_vs_obv": None,
    }

    if len(df) > window:
        average = float(volume.iloc[-window - 1:-1].mean())  # the 20 candles before the latest
        if average > 0:
            relative = float(volume.iloc[-1]) / average
            out["relative_volume"] = round(relative, 3)
            out["state"] = "high" if relative >= 1.5 else "low" if relative <= 0.5 else "normal"

    if len(df) > lookback:
        close = df["close"]
        obv_series = ind.obv(close, volume)
        obv_change = float(obv_series.iloc[-1] - obv_series.iloc[-1 - lookback])
        price_change = float(close.iloc[-1] - close.iloc[-1 - lookback])
        out["obv_trend"] = "rising" if obv_change > 0 else "falling" if obv_change < 0 else "flat"
        if price_change > 0 and obv_change < 0:
            out["price_vs_obv"] = "bearish_divergence"
        elif price_change < 0 and obv_change > 0:
            out["price_vs_obv"] = "bullish_divergence"
        elif price_change != 0 and obv_change != 0:
            out["price_vs_obv"] = "confirming"
    return out


def volatility_analysis(df, window=100):
    close, high, low = df["close"], df["high"], df["low"]
    out = {
        "atr_pct": None,
        "atr_ratio": None,
        "regime": None,
        "bandwidth_percentile": None,
        "squeeze": None,
        "last_candle_range_ratio": None,
    }

    atr_series = ind.atr(high, low, close, 14).dropna()
    if atr_series.empty:
        return out

    price = float(close.iloc[-1])
    current_atr = float(atr_series.iloc[-1])
    if price > 0:
        out["atr_pct"] = round(current_atr / price * 100, 4)

    history = atr_series.iloc[-window:]
    if len(history) >= 20:
        median = float(history.median())
        if median > 0:
            ratio = current_atr / median
            out["atr_ratio"] = round(ratio, 3)
            out["regime"] = "high" if ratio >= 1.5 else "low" if ratio <= 0.7 else "normal"

    if current_atr > 0:
        out["last_candle_range_ratio"] = round(float(high.iloc[-1] - low.iloc[-1]) / current_atr, 3)

    bandwidth = ind.bollinger(close)["bandwidth"].dropna()
    if len(bandwidth) >= 20:
        recent = bandwidth.iloc[-window:]
        percentile = float((recent <= recent.iloc[-1]).mean() * 100)
        out["bandwidth_percentile"] = round(percentile, 1)
        out["squeeze"] = percentile <= 20  # bands narrower than 80% of recent history
    return out