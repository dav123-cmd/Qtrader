import pandas as pd

from . import indicators as ind
from .conditions import volatility_analysis, volume_analysis
DAILY_OR_LONGER = ("1d", "1w")


def _last(series):
    if series is None or len(series) == 0:
        return None
    value = series.iloc[-1]
    return None if pd.isna(value) else round(float(value), 8)


def _cross(diff):
    """`diff` is fast minus slow. Report a cross on the latest candle only."""
    diff = diff.dropna()
    if len(diff) < 2:
        return None
    previous, current = diff.iloc[-2], diff.iloc[-1]
    if previous <= 0 < current:
        return "bullish_cross"
    if previous >= 0 > current:
        return "bearish_cross"
    return None


def _sign_state(value):
    if value is None:
        return None
    return "bullish" if value > 0 else "bearish" if value < 0 else "neutral"


def _trend(price, ema_20, ema_50):
    if None in (price, ema_20, ema_50):
        return None
    if ema_20 > ema_50 and price > ema_50:
        return "bullish"
    if ema_20 < ema_50 and price < ema_50:
        return "bearish"
    return "neutral"


def _rsi_state(value):
    if value is None:
        return None
    if value >= 70:
        return "overbought"
    if value <= 30:
        return "oversold"
    return "neutral"


def _stochastic_state(value):
    if value is None:
        return None
    if value >= 80:
        return "overbought"
    if value <= 20:
        return "oversold"
    return "neutral"


def _adx_state(value):
    if value is None:
        return None
    if value >= 25:
        return "trending"
    if value < 20:
        return "ranging"
    return "developing"


def _bollinger_position(price, bands):
    if price is None or bands["upper"] is None or bands["lower"] is None:
        return None
    if price > bands["upper"]:
        return "above_upper"
    if price < bands["lower"]:
        return "below_lower"
    return "inside"


def _cloud_position(price, senkou_a, senkou_b):
    if None in (price, senkou_a, senkou_b):
        return None
    if price > max(senkou_a, senkou_b):
        return "above"
    if price < min(senkou_a, senkou_b):
        return "below"
    return "inside"


def analyze_frame(df, timeframe=None):
    """Return structured indicator readings. Readings only, never trade decisions."""
    n = len(df)
    if n == 0:
        raise ValueError("No candles to analyse")

    close, high, low = df["close"], df["high"], df["low"]
    price = _last(close)
    notes = []

    macd_df = ind.macd(close)
    boll = ind.bollinger(close)
    stoch = ind.stochastic(high, low, close)
    adx_df = ind.adx(high, low, close)
    ichi = ind.ichimoku(high, low, close)
    atr_value = _last(ind.atr(high, low, close, 14))

    vwap_value = None
    if timeframe in DAILY_OR_LONGER:
        notes.append("vwap skipped: not meaningful on daily and weekly timeframes")
    elif float(df["volume"].sum()) == 0:
        notes.append("vwap unavailable: this data source provides no volume")
    else:
        vwap_value = _last(ind.vwap(high, low, close, df["volume"]))

    fibonacci = ind.fibonacci_retracement(high, low)
    if fibonacci is not None and price is not None:
        nearest = min(fibonacci["levels"].items(), key=lambda kv: abs(kv[1] - price))
        fibonacci["nearest_level"] = nearest[0]
        fibonacci["nearest_distance_pct"] = round(abs(nearest[1] - price) / price * 100, 4)

    indicators = {
        "close": price,
        "sma_20": _last(ind.sma(close, 20)),
        "sma_50": _last(ind.sma(close, 50)),
        "sma_200": _last(ind.sma(close, 200)),
        "ema_20": _last(ind.ema(close, 20)),
        "ema_50": _last(ind.ema(close, 50)),
        "rsi_14": _last(ind.rsi(close, 14)),
        "macd": {name: _last(macd_df[name]) for name in ("macd", "signal", "histogram")},
        "bollinger": {
            name: _last(boll[name])
            for name in ("middle", "upper", "lower", "percent_b", "bandwidth")
        },
        "atr_14": atr_value,
        "atr_pct": round(atr_value / price * 100, 4) if atr_value and price else None,
        "stochastic": {"k": _last(stoch["k"]), "d": _last(stoch["d"])},
        "adx": {name: _last(adx_df[name]) for name in ("adx", "plus_di", "minus_di")},
        "vwap": vwap_value,
        "ichimoku": {name: _last(ichi[name]) for name in ("tenkan", "kijun", "senkou_a", "senkou_b")},
        "fibonacci": fibonacci,
    }

    signals = {
        "trend": _trend(price, indicators["ema_20"], indicators["ema_50"]),
        "rsi_state": _rsi_state(indicators["rsi_14"]),
        "macd_state": None,
        "macd_cross": _cross(macd_df["histogram"]),
        "bollinger_position": _bollinger_position(price, indicators["bollinger"]),
        "stochastic_state": _stochastic_state(indicators["stochastic"]["k"]),
        "stochastic_cross": _cross(stoch["k"] - stoch["d"]),
        "adx_state": _adx_state(indicators["adx"]["adx"]),
        "di_direction": None,
        "vwap_position": None,
        "ichimoku_cloud_position": _cloud_position(
            price, indicators["ichimoku"]["senkou_a"], indicators["ichimoku"]["senkou_b"]
        ),
        "ichimoku_tk": _sign_state(
            None if None in (indicators["ichimoku"]["tenkan"], indicators["ichimoku"]["kijun"])
            else indicators["ichimoku"]["tenkan"] - indicators["ichimoku"]["kijun"]
        ),
        "ichimoku_cloud": _sign_state(
            None if None in (indicators["ichimoku"]["senkou_a"], indicators["ichimoku"]["senkou_b"])
            else indicators["ichimoku"]["senkou_a"] - indicators["ichimoku"]["senkou_b"]
        ),
        "chikou_state": _sign_state(
            float(close.iloc[-1] - close.iloc[-27]) if n > 26 else None
        ),
    }

    hist = macd_df["histogram"].dropna()
    if len(hist):
        signals["macd_state"] = _sign_state(float(hist.iloc[-1]))

    plus_di, minus_di = indicators["adx"]["plus_di"], indicators["adx"]["minus_di"]
    if plus_di is not None and minus_di is not None:
        signals["di_direction"] = _sign_state(plus_di - minus_di)

    if vwap_value is not None and price is not None:
        signals["vwap_position"] = "above" if price > vwap_value else "below"

    warnings = []
    for name in ("sma_20", "sma_50", "sma_200", "ema_20", "ema_50", "rsi_14", "atr_14"):
        if indicators[name] is None:
            warnings.append(f"{name} unavailable with {n} candles")
    checks = {
        "macd": indicators["macd"]["signal"],
        "bollinger": indicators["bollinger"]["middle"],
        "stochastic": indicators["stochastic"]["d"],
        "adx": indicators["adx"]["adx"],
        "ichimoku_cloud": indicators["ichimoku"]["senkou_b"],
        "fibonacci": fibonacci,
    }
    for name, value in checks.items():
        if value is None:
            warnings.append(f"{name} unavailable with {n} candles")

    return {
        "meta": {
            "candles": n,
            "first_timestamp": df.index[0].isoformat(),
            "last_timestamp": df.index[-1].isoformat(),
            "warnings": warnings,
            "notes": notes,
        },
        "indicators": indicators,
        "signals": signals,
         "volume": volume_analysis(df),
        "volatility": volatility_analysis(df),
    }