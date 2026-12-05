import json

import pandas as pd

from trading_strategies.context import compute_context
from trading_strategies.evaluation import TRADE_COLUMNS, cluster_stats
from trading_strategies.simulate import simulate_trades

from .engine import BacktestError
from .grids import grid_combos

# The bar for "promising", fixed in advance
MIN_TRAIN_TRADES, MIN_OOS_TRADES, MIN_T, MIN_POSITIVE_FOLDS = 30, 100, 2.0, 0.6
NOTES = [
    "Parameters are chosen on each training window only, then applied to the next unseen test window.",
    "Only the pooled out-of-sample trades count. In-sample results are shown for comparison and are always flattering.",
    "Promising is not validated. Confirm with the strategy registry (evaluate_strategies) and forward testing.",
]


def _all_trades(strategy, frames, contexts, cost_r):
    spec, rows = strategy.spec, []
    for symbol, frame in frames.items():
        ctx = contexts[symbol]
        long_mask, short_mask = strategy.masks(frame, ctx)
        for trade in simulate_trades(frame, ctx["atr"], long_mask, short_mask, spec.stop_mult,
                                     spec.target_rr, spec.horizon, cost_r):
            rows.append({**trade, "symbol": symbol})
    trades = pd.DataFrame(rows, columns=TRADE_COLUMNS)
    return trades.sort_values("entry_time").reset_index(drop=True) if len(trades) else trades


def walk_forward(frames, make_strategy, grid, train_candles=2000, test_candles=500, cost_r=0.05,
                 min_train_trades=MIN_TRAIN_TRADES):
    """make_strategy(params) returns a strategy. The windows slide forward by one test window at a time."""
    if not frames:
        raise BacktestError("There are no candles to test.")
    all_times = None
    for frame in frames.values():
        all_times = frame.index if all_times is None else all_times.union(frame.index)
    n = len(all_times)
    needed = train_candles + 2 * test_candles
    if n < needed:
        raise BacktestError(f"Not enough history: {n} candles on the shared timeline, and at least {needed} are "
                            "needed. Run collect_history, or use shorter windows.")

    contexts = {symbol: compute_context(frame) for symbol, frame in frames.items()}
    combos = grid_combos(grid)
    per_combo = [_all_trades(make_strategy(combo), frames, contexts, cost_r) for combo in combos]
    target_rr = make_strategy(combos[0]).spec.target_rr

    folds, oos_parts, start = [], [], 0
    while start + train_candles + test_candles <= n:
        t0, t1 = all_times[start], all_times[start + train_candles]
        t_end = all_times[start + train_candles + test_candles - 1]
        best = None
        for k, trades in enumerate(per_combo):
            train = trades[(trades["entry_time"] >= t0) & (trades["exit_time"] < t1)]
            if len(train) < min_train_trades:
                continue
            mean = float(train["r_net"].mean())
            if best is None or mean > best[1]:
                best = (k, mean, len(train))

        fold = {"fold": len(folds) + 1, "train_start": t0.isoformat(), "train_end": t1.isoformat(),
                "test_start": t1.isoformat(), "test_end": t_end.isoformat(),
                "chosen": None, "train": None, "test": None}
        if best is None:
            fold["reason"] = f"No parameter set produced {min_train_trades} training trades, so the fold sat out."
        else:
            k, mean, count = best
            test = per_combo[k][(per_combo[k]["entry_time"] >= t1) & (per_combo[k]["entry_time"] <= t_end)]
            fold["chosen"] = combos[k]
            fold["train"] = {"trades": count, "mean_r": mean}
            fold["test"] = {"trades": len(test),
                            "hit_rate": float((test["outcome"] == "target").mean()) if len(test) else None,
                            "mean_r": float(test["r_net"].mean()) if len(test) else None}
            if len(test):
                oos_parts.append(test)
        folds.append(fold)
        start += test_candles

    oos = pd.concat(oos_parts) if oos_parts else pd.DataFrame(columns=TRADE_COLUMNS)
    stats = cluster_stats(oos, target_rr, 0.0)  # r_net is already net of costs
    traded = [f for f in folds if f["test"] and f["test"]["trades"] >= 5]
    positive = [f for f in traded if f["test"]["mean_r"] > 0]
    in_sample = [f["train"]["mean_r"] for f in folds if f["chosen"]]
    in_sample_mean = sum(in_sample) / len(in_sample) if in_sample else None
    efficiency = (stats["mean_r"] / in_sample_mean
                  if in_sample_mean and in_sample_mean > 0 and stats["mean_r"] is not None else None)

    problems = []
    if stats["trades"] < MIN_OOS_TRADES:
        problems.append(f"only {stats['trades']} out-of-sample trades (need {MIN_OOS_TRADES})")
    if stats["mean_r"] is None or stats["mean_r"] <= 0:
        problems.append("out-of-sample net mean R is not positive")
    if stats["t_stat"] is None or stats["t_stat"] < MIN_T:
        problems.append(f"out-of-sample t-statistic below {MIN_T}")
    if not traded or len(positive) / len(traded) < MIN_POSITIVE_FOLDS:
        problems.append(f"fewer than {MIN_POSITIVE_FOLDS:.0%} of folds were profitable out of sample")

    choices = {}
    for fold in folds:
        if fold["chosen"]:
            key = json.dumps(fold["chosen"], sort_keys=True)
            choices[key] = choices.get(key, 0) + 1

    return {"kind": "walk_forward", "verdict": "promising" if not problems else "no robust edge",
            "problems": problems, "oos": stats, "efficiency": efficiency,
            "in_sample_mean_r": in_sample_mean, "positive_folds": len(positive), "folds_with_trades": len(traded),
            "parameter_choices": choices, "folds": folds, "grid": grid, "combos": len(combos),
            "windows": {"train_candles": train_candles, "test_candles": test_candles, "timeline_candles": n},
            "cost_r": cost_r, "notes": NOTES}