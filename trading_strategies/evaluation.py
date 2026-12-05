import numpy as np
import pandas as pd

from .context import compute_context
from .simulate import simulate_trades

# The bar, fixed before looking at any result
MIN_TRADES_DEV, MIN_T_DEV, MIN_STABILITY = 150, 2.5, 0.8
MIN_TRADES_HOLDOUT, MIN_T_HOLDOUT = 40, 2.0
TRADE_COLUMNS = ["entry_time", "exit_time", "side", "outcome", "r_gross", "r_net", "symbol"]


def break_even_hit_rate(target_rr, cost_r):
    return (1 + cost_r) / (1 + target_rr)


def cluster_stats(trades, target_rr, cost_r):
    """Mean net R with a standard error that treats trades on the same day as one cluster,
    because trades in correlated markets on the same day are not independent."""
    base = {"trades": len(trades), "break_even_hit_rate": break_even_hit_rate(target_rr, cost_r)}
    if len(trades) == 0:
        return {**base, "hit_rate": None, "mean_r": None, "se": None, "t_stat": None, "total_r": 0.0}
    r = trades["r_net"].to_numpy(dtype=float)
    mean = float(r.mean())
    days = trades["entry_time"].dt.date.to_numpy()
    cluster_sums = pd.Series(r - mean).groupby(days).sum()
    se = float(np.sqrt((cluster_sums ** 2).sum()) / len(r))
    return {**base, "hit_rate": float((trades["outcome"] == "target").mean()), "mean_r": mean, "se": se,
            "t_stat": mean / se if se > 0 else None, "total_r": float(r.sum())}


def slice_stability(trades, start, end, n_slices=5, min_trades=20):
    edges = pd.date_range(start, end, periods=n_slices + 1)
    slices = []
    for i in range(n_slices):
        if len(trades):
            upper = (trades["entry_time"] <= edges[i + 1]) if i == n_slices - 1 else (trades["entry_time"] < edges[i + 1])
            sub = trades[(trades["entry_time"] >= edges[i]) & upper]
        else:
            sub = trades
        slices.append({"start": edges[i].isoformat(), "trades": len(sub),
                       "mean_r": float(sub["r_net"].mean()) if len(sub) else None})
    eligible = [s for s in slices if s["trades"] >= min_trades]
    positive = [s for s in eligible if s["mean_r"] > 0]
    return {"slices": slices, "eligible": len(eligible),
            "positive_share": len(positive) / len(eligible) if eligible else None}


def _dev_problems(stats, stability):
    problems = []
    if stats["trades"] < MIN_TRADES_DEV:
        problems.append(f"only {stats['trades']} trades (need {MIN_TRADES_DEV})")
    if stats["mean_r"] is None or stats["mean_r"] <= 0:
        problems.append("net mean R is not positive")
    if stats["t_stat"] is None or stats["t_stat"] < MIN_T_DEV:
        problems.append(f"t-statistic below {MIN_T_DEV}")
    share = stability["positive_share"]
    if stability["eligible"] < 3 or share is None or share < MIN_STABILITY:
        problems.append("results are not stable across time slices")
    return problems


def _holdout_problems(stats):
    problems = []
    if stats["trades"] < MIN_TRADES_HOLDOUT:
        problems.append(f"only {stats['trades']} trades (need {MIN_TRADES_HOLDOUT})")
    if stats["mean_r"] is None or stats["mean_r"] <= 0:
        problems.append("net mean R is not positive")
    if stats["t_stat"] is None or stats["t_stat"] < MIN_T_HOLDOUT:
        problems.append(f"t-statistic below {MIN_T_HOLDOUT}")
    return problems


def _by_market(trades, markets):
    if not markets or len(trades) == 0:
        return {}
    tagged = trades.assign(market=trades["symbol"].map(markets))
    return {market: {"trades": len(group), "hit_rate": float((group["outcome"] == "target").mean()),
                     "mean_r": float(group["r_net"].mean())}
            for market, group in tagged.groupby("market")}


def evaluate_strategy(strategy, frames, markets=None, cost_r=0.05, holdout_fraction=0.2):
    """frames: {symbol: OHLC DataFrame}. Development screen first; the hold-out is used only if it passes."""
    spec = strategy.spec
    all_times = None
    for frame in frames.values():
        all_times = frame.index if all_times is None else all_times.union(frame.index)
    hold_start = all_times[int(len(all_times) * (1 - holdout_fraction))]

    rows = []
    for symbol, frame in frames.items():
        ctx = compute_context(frame)
        long_mask, short_mask = strategy.masks(frame, ctx)
        for trade in simulate_trades(frame, ctx["atr"], long_mask, short_mask, spec.stop_mult,
                                     spec.target_rr, spec.horizon, cost_r):
            rows.append({**trade, "symbol": symbol})
    trades = pd.DataFrame(rows, columns=TRADE_COLUMNS)
    if len(trades):
        trades = trades.sort_values("entry_time").reset_index(drop=True)
        dev = trades[(trades["entry_time"] < hold_start) & (trades["exit_time"] < hold_start)]
        hold = trades[trades["entry_time"] >= hold_start]
    else:
        dev = hold = trades

    dev_stats = cluster_stats(dev, spec.target_rr, cost_r)
    stability = slice_stability(dev, all_times[0], hold_start)
    result = {"holdout_start": hold_start.isoformat(), "dev": dev_stats, "stability": stability,
              "by_market": _by_market(dev, markets), "holdout": None}

    problems = _dev_problems(dev_stats, stability)
    if problems:
        result.update(status="rejected",
                      reason="Failed the development screen: " + "; ".join(problems) + ". The hold-out was not used.")
        return result

    hold_stats = cluster_stats(hold, spec.target_rr, cost_r)
    result["holdout"] = hold_stats
    problems = _holdout_problems(hold_stats)
    if problems:
        result.update(status="rejected", reason="Failed the hold-out: " + "; ".join(problems))
    else:
        result.update(status="validated", reason="Passed the development screen and the hold-out.")
    return result