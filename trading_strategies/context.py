import numpy as np
import pandas as pd

from technical_analysis import indicators as ind


def classify_regime(adx, atr_ratio, bw_pct):
    """Vectorised regime labels. Order matters: volatility overrides everything else."""
    adx, atr_ratio, bw_pct = (np.asarray(x, dtype=float) for x in (adx, atr_ratio, bw_pct))
    conditions = [
        np.isnan(adx) | np.isnan(atr_ratio) | np.isnan(bw_pct),
        atr_ratio >= 1.5,
        (bw_pct <= 25) & (adx < 25),
        adx >= 25,
        adx < 20,
    ]
    return np.select(conditions, ["unknown", "volatile", "compression", "trending", "ranging"],
                     default="transition")


def regime_of(adx, atr_ratio, bw_pct):
    return str(classify_regime(adx, atr_ratio, bw_pct))


def compute_context(df):
    """Indicator columns the strategies and the regime classifier use. Every value uses past data only."""
    close, high, low = df["close"], df["high"], df["low"]
    atr = ind.atr(high, low, close, 14)
    adx = ind.adx(high, low, close)
    boll = ind.bollinger(close)
    ctx = pd.DataFrame({
        "atr": atr,
        "atr_ratio": atr / atr.rolling(100).median(),
        "adx": adx["adx"], "plus_di": adx["plus_di"], "minus_di": adx["minus_di"],
        "ema20": ind.ema(close, 20), "ema50": ind.ema(close, 50),
        "rsi": ind.rsi(close, 14),
        "bb_upper": boll["upper"], "bb_lower": boll["lower"], "bb_mid": boll["middle"],
        "don_high": high.rolling(20).max().shift(1), "don_low": low.rolling(20).min().shift(1),
        "bw_pct": boll["bandwidth"].rolling(100).apply(lambda w: (w <= w[-1]).mean() * 100, raw=True),
    }, index=df.index)
    ctx["regime"] = classify_regime(ctx["adx"], ctx["atr_ratio"], ctx["bw_pct"])
    return ctx