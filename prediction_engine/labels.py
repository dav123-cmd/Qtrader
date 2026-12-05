import numpy as np
import pandas as pd

TARGET, STOP, TIMEOUT = 1.0, -1.0, 0.0


def triple_barrier(high, low, close, atr, side, stop_mult=1.5, target_rr=2.0, horizon=24):
    """For each candle t: enter at close[t], stop at stop_mult*ATR, target at target_rr times that risk.

    Looks at candles t+1 .. t+horizon. Returns (outcome, r) arrays; rows that cannot be labelled are NaN.
    side: +1 long, -1 short. If a candle touches both barriers, it counts as a stop (pessimistic).
    """
    n = len(close)
    outcome = np.full(n, np.nan)
    r = np.full(n, np.nan)

    for t in range(n - horizon):
        a = atr[t]
        if not np.isfinite(a) or a <= 0:
            continue
        entry = close[t]
        risk = stop_mult * a
        stop = entry - side * risk
        target = entry + side * target_rr * risk

        for k in range(1, horizon + 1):
            h, l = high[t + k], low[t + k]
            stop_hit = (l <= stop) if side == 1 else (h >= stop)
            target_hit = (h >= target) if side == 1 else (l <= target)
            if stop_hit:
                outcome[t], r[t] = STOP, -1.0
                break
            if target_hit:
                outcome[t], r[t] = TARGET, target_rr
                break
        else:
            outcome[t] = TIMEOUT
            r[t] = np.clip(side * (close[t + horizon] - entry) / risk, -1.0, target_rr)
    return outcome, r


def label_frame(df, atr, stop_mult, target_rr, horizon):
    high, low, close = (df[c].to_numpy(dtype=float) for c in ("high", "low", "close"))
    atr_values = atr.to_numpy(dtype=float)

    labels = {}
    for side, name in ((1, "long"), (-1, "short")):
        outcome, r = triple_barrier(high, low, close, atr_values, side, stop_mult, target_rr, horizon)
        labels[f"outcome_{name}"] = outcome
        labels[f"r_{name}"] = r
        labels[f"y_{name}"] = np.where(np.isnan(outcome), np.nan, (outcome == TARGET).astype(float))

    frame = pd.DataFrame(labels, index=df.index)
    # The label for candle t depends on candles up to t+horizon. Splits use this to purge overlaps.
    frame["label_end"] = pd.Series(df.index, index=df.index).shift(-horizon)
    return frame