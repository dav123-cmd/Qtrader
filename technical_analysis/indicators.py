import numpy as np
import pandas as pd


def _check_period(period):
    if not isinstance(period, int) or period < 1:
        raise ValueError("period must be a positive integer")


def _rma(series, period):
    """Wilder's smoothing: first value is a simple average, then a running average."""
    values = series.to_numpy(dtype=float)
    out = np.full(len(values), np.nan)
    valid = np.flatnonzero(~np.isnan(values))
    if len(valid) >= period:
        start = valid[0]
        seed = start + period - 1
        if seed < len(values):
            out[seed] = values[start:seed + 1].mean()
            for i in range(seed + 1, len(values)):
                out[i] = (out[i - 1] * (period - 1) + values[i]) / period
    return pd.Series(out, index=series.index)


def sma(close, period):
    _check_period(period)
    return close.rolling(period).mean()


def ema(close, period):
    _check_period(period)
    return close.ewm(span=period, adjust=False, min_periods=period).mean()


def rsi(close, period=14):
    _check_period(period)
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = _rma(gain, period)
    avg_loss = _rma(loss, period)
    out = 100 - 100 / (1 + avg_gain / avg_loss)          # no losses -> 100
    out = out.where(~((avg_gain == 0) & (avg_loss == 0)), 50.0)  # flat price -> 50
    return out


def macd(close, fast=12, slow=26, signal=9):
    macd_line = ema(close, fast) - ema(close, slow)
    signal_line = ema(macd_line.dropna(), signal).reindex(close.index)
    return pd.DataFrame({
        "macd": macd_line,
        "signal": signal_line,
        "histogram": macd_line - signal_line,
    })


def bollinger(close, period=20, k=2.0):
    _check_period(period)
    middle = close.rolling(period).mean()
    std = close.rolling(period).std(ddof=0)
    upper = middle + k * std
    lower = middle - k * std
    return pd.DataFrame({
        "middle": middle,
        "upper": upper,
        "lower": lower,
        "percent_b": (close - lower) / (upper - lower),
        "bandwidth": (upper - lower) / middle,
    })


def _true_range(high, low, close):
    prev_close = close.shift(1)
    return pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1
    ).max(axis=1)


def atr(high, low, close, period=14):
    _check_period(period)
    return _rma(_true_range(high, low, close), period)

def stochastic(high, low, close, period=14, smooth_k=3, smooth_d=3):
    _check_period(period)
    lowest = low.rolling(period).min()
    highest = high.rolling(period).max()
    span = highest - lowest
    raw = (100 * (close - lowest) / span).mask(span == 0)  # flat range -> undefined
    k = raw.rolling(smooth_k).mean()
    d = k.rolling(smooth_d).mean()
    return pd.DataFrame({"k": k, "d": d})


def adx(high, low, close, period=14):
    _check_period(period)
    up = high.diff()
    down = -low.diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0).where(up.notna())
    minus_dm = down.where((down > up) & (down > 0), 0.0).where(down.notna())

    true_range = _true_range(high, low, close).copy()
    if len(true_range):
        true_range.iloc[0] = np.nan  # first candle has no previous close

    smoothed_tr = _rma(true_range, period)
    plus_di = (100 * _rma(plus_dm, period) / smoothed_tr).mask(smoothed_tr == 0, 0.0)
    minus_di = (100 * _rma(minus_dm, period) / smoothed_tr).mask(smoothed_tr == 0, 0.0)

    total = plus_di + minus_di
    dx = (100 * (plus_di - minus_di).abs() / total).mask(total == 0, 0.0)
    return pd.DataFrame({"adx": _rma(dx, period), "plus_di": plus_di, "minus_di": minus_di})


def vwap(high, low, close, volume):
    """Volume-weighted average price, restarting at 00:00 UTC each day."""
    typical = (high + low + close) / 3
    day = close.index.normalize()
    cum_pv = (typical * volume).groupby(day).cumsum()
    cum_volume = volume.groupby(day).cumsum()
    return (cum_pv / cum_volume).mask(cum_volume == 0)


def ichimoku(high, low, close, tenkan=9, kijun=26, senkou_b=52, displacement=26):
    def midpoint(period):
        return (high.rolling(period).max() + low.rolling(period).min()) / 2

    tenkan_line = midpoint(tenkan)
    kijun_line = midpoint(kijun)
    return pd.DataFrame({
        "tenkan": tenkan_line,
        "kijun": kijun_line,
        # Cloud values as plotted: shifted forward, so index i holds the cloud drawn at candle i
        "senkou_a": ((tenkan_line + kijun_line) / 2).shift(displacement),
        "senkou_b": midpoint(senkou_b).shift(displacement),
        "chikou": close.shift(-displacement),
    })


FIB_RATIOS = (0.236, 0.382, 0.5, 0.618, 0.786)


def fibonacci_retracement(high, low, lookback=100):
    """Retracement levels from the highest high and lowest low of the last `lookback` candles."""
    if len(high) < lookback:
        return None
    window_high = high.iloc[-lookback:]
    window_low = low.iloc[-lookback:]
    swing_high = float(window_high.max())
    swing_low = float(window_low.min())
    span = swing_high - swing_low
    if span <= 0:
        return None

    high_pos = int(np.argmax(window_high.to_numpy()))
    low_pos = int(np.argmin(window_low.to_numpy()))
    direction = "up" if low_pos < high_pos else "down"  # which extreme came first
    if direction == "up":
        levels = {str(r): round(swing_high - r * span, 8) for r in FIB_RATIOS}
    else:
        levels = {str(r): round(swing_low + r * span, 8) for r in FIB_RATIOS}

    return {
        "direction": direction,
        "swing_high": round(swing_high, 8),
        "swing_low": round(swing_low, 8),
        "swing_high_time": window_high.index[high_pos].isoformat(),
        "swing_low_time": window_low.index[low_pos].isoformat(),
        "levels": levels,
    }

def obv(close, volume):
    """On-balance volume: running total of volume, signed by the price direction."""
    direction = np.sign(close.diff()).fillna(0)
    return (direction * volume).cumsum()