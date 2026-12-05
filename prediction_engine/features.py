import numpy as np
import pandas as pd

from technical_analysis import indicators as ind

FEATURE_COLUMNS = [
    "ret_1", "ret_3", "ret_6", "ret_12", "ret_24",
    "atr_pct", "atr_ratio", "realized_vol_24", "bb_bandwidth", "range_vs_atr",
    "ema20_dist", "ema50_dist", "ema20_vs_50", "sma200_dist",
    "rsi", "macd_hist", "stoch_k", "adx", "di_diff",
    "bb_percent_b", "range_pos_24", "dist_high_100", "dist_low_100",
    "hour_sin", "hour_cos", "dow_sin", "dow_cos",
]


def build_features(df):
    """Scale-free features for every candle. Row t uses only candles up to and including t."""
    close, high, low = df["close"], df["high"], df["low"]
    atr = ind.atr(high, low, close, 14)
    safe_atr = atr.where(atr > 0)
    log_close = np.log(close)

    f = pd.DataFrame(index=df.index)
    for n in (1, 3, 6, 12, 24):
        f[f"ret_{n}"] = log_close.diff(n)

    boll = ind.bollinger(close)
    f["atr_pct"] = atr / close
    f["atr_ratio"] = atr / atr.rolling(100).median()
    f["realized_vol_24"] = log_close.diff().rolling(24).std()
    f["bb_bandwidth"] = boll["bandwidth"]
    f["range_vs_atr"] = (high - low) / safe_atr

    ema20, ema50 = ind.ema(close, 20), ind.ema(close, 50)
    f["ema20_dist"] = (close - ema20) / safe_atr
    f["ema50_dist"] = (close - ema50) / safe_atr
    f["ema20_vs_50"] = (ema20 - ema50) / safe_atr
    f["sma200_dist"] = (close - ind.sma(close, 200)) / safe_atr

    adx = ind.adx(high, low, close)
    f["rsi"] = ind.rsi(close, 14) / 100
    f["macd_hist"] = ind.macd(close)["histogram"] / safe_atr
    f["stoch_k"] = ind.stochastic(high, low, close)["k"] / 100
    f["adx"] = adx["adx"] / 100
    f["di_diff"] = (adx["plus_di"] - adx["minus_di"]) / 100

    low24, high24 = low.rolling(24).min(), high.rolling(24).max()
    f["bb_percent_b"] = boll["percent_b"]
    f["range_pos_24"] = (close - low24) / (high24 - low24).where(high24 > low24)
    f["dist_high_100"] = (high.rolling(100).max() - close) / safe_atr
    f["dist_low_100"] = (close - low.rolling(100).min()) / safe_atr

    hour, weekday = df.index.hour, df.index.dayofweek
    f["hour_sin"] = np.sin(2 * np.pi * hour / 24)
    f["hour_cos"] = np.cos(2 * np.pi * hour / 24)
    f["dow_sin"] = np.sin(2 * np.pi * weekday / 7)
    f["dow_cos"] = np.cos(2 * np.pi * weekday / 7)

    return f[FEATURE_COLUMNS].replace([np.inf, -np.inf], np.nan)