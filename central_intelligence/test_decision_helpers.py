from datetime import datetime, timezone

UTC = timezone.utc
NOW = datetime(2026, 1, 5, 12, 30, tzinfo=UTC)
LAST_CANDLE = "2026-01-05T11:00:00+00:00"  # a 1h candle that closed at 12:00


def make_evidence(direction="bullish", **overrides):
    bull = direction == "bullish"
    d = direction
    biases = [{"timeframe": t, "bias": d, "score": 1.0, "data_type": "historical", "source": "kraken"}
              for t in ("1d", "4h", "1h", "15m")]
    evidence = {
        "instrument": "EURUSD", "market": "forex", "trade_timeframe": "1h", "feed": "live",
        "mtf": {"timeframes": biases, "overall": {
            "bias": d, "score": 1.0, "alignment": f"aligned_{d}", "agreement_ratio": 1.0,
            "relationship": "lower_confirms_higher", "conflicts": [], "summary": "all agree"}},
        "analysis": {
            "meta": {"candles": 300, "last_timestamp": LAST_CANDLE,
                     "data_type": "historical", "source": "kraken"},
            "indicators": {"close": 100.0, "atr_14": 1.0, "rsi_14": 55.0},
            "signals": {"trend": d, "macd_state": d, "adx_state": "trending"},
            "volatility": {"regime": "normal"},
            "volume": {"available": True, "state": "normal", "price_vs_obv": "confirming"},
        },
        "structure": {
            "trend": d, "last_event": None,
            "last_swing_low": {"price": 98.0, "time": "x"} if bull else None,
            "last_swing_high": None if bull else {"price": 102.0, "time": "y"},
            "support_resistance": {"nearest_support": None, "nearest_resistance": None},
        },
    }
    for key, value in overrides.items():
        evidence[key] = value
    return evidence