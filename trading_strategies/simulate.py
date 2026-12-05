import numpy as np


def simulate_trades(df, atr, long_mask, short_mask, stop_mult, target_rr, horizon, cost_r):
    """Sequential trades, one at a time. Entry at the signal candle's close, same rules as the ML labels:
    a candle touching both barriers counts as a stop. A trade that cannot finish inside the data is dropped."""
    high, low, close = (df[c].to_numpy(dtype=float) for c in ("high", "low", "close"))
    atr_values = atr.to_numpy(dtype=float)
    fire_long = long_mask.to_numpy(dtype=bool)
    fire_short = short_mask.to_numpy(dtype=bool)
    times, n = df.index, len(df)

    trades, i = [], 0
    while i < n - 1:
        if fire_long[i] == fire_short[i]:  # no signal, or both at once (ambiguous)
            i += 1
            continue
        side = 1 if fire_long[i] else -1
        a = atr_values[i]
        if not np.isfinite(a) or a <= 0:
            i += 1
            continue

        entry, risk = close[i], stop_mult * a
        stop, target = entry - side * risk, entry + side * target_rr * risk
        exit_idx, outcome, r = None, "timeout", 0.0
        for k in range(i + 1, min(n - 1, i + horizon) + 1):
            stop_hit = low[k] <= stop if side == 1 else high[k] >= stop
            target_hit = high[k] >= target if side == 1 else low[k] <= target
            if stop_hit:
                exit_idx, outcome, r = k, "stop", -1.0
                break
            if target_hit:
                exit_idx, outcome, r = k, "target", float(target_rr)
                break
        if exit_idx is None:
            if i + horizon > n - 1:
                break
            exit_idx = i + horizon
            r = float(np.clip(side * (close[exit_idx] - entry) / risk, -1.0, target_rr))

        trades.append({"entry_time": times[i], "exit_time": times[exit_idx],
                       "side": "long" if side == 1 else "short", "outcome": outcome,
                       "r_gross": r, "r_net": r - cost_r})
        i = exit_idx + 1
    return trades