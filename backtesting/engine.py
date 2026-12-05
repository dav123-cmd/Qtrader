from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Optional

import numpy as np
import pandas as pd

from market_data.types import CandleData
from paper_trading.engine import close_metrics, simulate_position
from risk_management.engine import AccountState, evaluate_trade
from risk_management.exposure import PositionExposure
from risk_management.limits import resolve_limits
from trading_strategies.context import compute_context
from trading_strategies.evaluation import cluster_stats

DEFAULT_SPREAD_PCT = {"forex": 0.01, "crypto": 0.05, "stocks": 0.03, "indices": 0.02, "commodities": 0.03}
MAX_CURVE_POINTS = 400
MAX_TRADES_STORED = 1000
NOTES = [
    "Equity is realised profit and loss on closed trades. Open trades are not marked to market, so drawdowns "
    "inside a trade are understated.",
    "Fills happen at the next candle's open plus a spread. Stops that are gapped through fill at the gap price.",
    "Every signal passes the risk engine at the time it appears and again when the order fills.",
    "Trades entered inside the date range are followed to their natural exit, even if it falls after the end date.",
]


class BacktestError(ValueError):
    pass


@dataclass
class BacktestConfig:
    start_equity: float = 10000.0
    profile: str = "moderate"
    overrides: dict = field(default_factory=dict)
    spread_pct: dict = field(default_factory=lambda: dict(DEFAULT_SPREAD_PCT))
    fill_window_hours: int = 3
    max_candles: int = 24
    candle_seconds: int = 3600
    start: Optional[pd.Timestamp] = None
    end: Optional[pd.Timestamp] = None


def _candles(frame):
    volume = frame["volume"] if "volume" in frame else pd.Series(0.0, index=frame.index)
    return [CandleData(ts, float(o), float(h), float(l), float(c), float(v))
            for ts, o, h, l, c, v in zip(frame.index, frame["open"], frame["high"], frame["low"],
                                         frame["close"], volume)]


def compute_metrics(trades, equity_values, start_equity):
    final = float(equity_values[-1]) if equity_values else float(start_equity)
    peak, max_dd = float(start_equity), 0.0
    for value in equity_values:
        peak = max(peak, value)
        if peak > 0:
            max_dd = max(max_dd, (peak - value) / peak * 100)
    metrics = {"trades": len(trades), "final_equity": round(final, 2),
               "total_return_pct": round((final / start_equity - 1) * 100, 3),
               "max_drawdown_pct": round(max_dd, 3)}
    if not trades:
        return {**metrics, "win_rate": None, "profit_factor": None, "expectancy_r": None, "t_stat": None,
                "avg_bars": None, "longest_losing_streak": 0, "best_trade": None, "worst_trade": None,
                "total_spread_cost": 0.0}

    pnls = [t["pnl"] for t in trades]
    gross_win = sum(p for p in pnls if p > 0)
    gross_loss = -sum(p for p in pnls if p < 0)
    longest = streak = 0
    for p in pnls:
        streak = streak + 1 if p < 0 else 0
        longest = max(longest, streak)

    with_r = [t for t in trades if t.get("r_multiple") is not None]
    expectancy = t_stat = None
    if with_r:
        frame = pd.DataFrame({"entry_time": pd.to_datetime([t["fill_time"] for t in with_r], utc=True),
                              "outcome": "other", "r_net": [t["r_multiple"] for t in with_r]})
        stats = cluster_stats(frame, target_rr=2.0, cost_r=0.0)
        expectancy, t_stat = stats["mean_r"], stats["t_stat"]

    return {**metrics,
            "win_rate": round(sum(1 for p in pnls if p > 0) / len(pnls), 4),
            "profit_factor": round(gross_win / gross_loss, 3) if gross_loss > 0 else None,
            "expectancy_r": None if expectancy is None else round(expectancy, 4),
            "t_stat": None if t_stat is None else round(t_stat, 2),
            "avg_bars": round(sum(t["bars_held"] for t in trades) / len(trades), 1),
            "longest_losing_streak": longest, "best_trade": round(max(pnls), 2), "worst_trade": round(min(pnls), 2),
            "total_spread_cost": round(sum(t.get("spread_cost") or 0.0 for t in trades), 2)}


def monte_carlo(rs, risk_fraction, n_paths=1000, seed=7, min_trades=20):
    """Reshuffle (resample) the trades' R-multiples to see how much the result depended on their order."""
    values = np.asarray([r for r in rs if r is not None], dtype=float)
    if len(values) < min_trades:
        return None
    rng = np.random.default_rng(seed)
    draws = values[rng.integers(0, len(values), size=(n_paths, len(values)))]
    paths = np.cumprod(np.clip(1 + draws * risk_fraction, 0.0, None), axis=1)
    paths = np.concatenate([np.ones((n_paths, 1)), paths], axis=1)
    drawdown = 1 - paths / np.maximum.accumulate(paths, axis=1)

    def spread(a):
        return {"p5": float(np.percentile(a, 5)), "p50": float(np.percentile(a, 50)),
                "p95": float(np.percentile(a, 95))}

    return {"paths": n_paths, "trades": int(len(values)), "risk_fraction": risk_fraction,
            "final_return_pct": spread((paths[:, -1] - 1) * 100),
            "max_drawdown_pct": spread(drawdown.max(axis=1) * 100),
            "note": "Trades are resampled with replacement and sized at a fixed risk fraction. It ignores "
                    "clustering of trades in time, so treat it as a rough guide to luck, not a forecast."}


def _downsample(curve):
    if len(curve) > MAX_CURVE_POINTS:
        step = -(-len(curve) // MAX_CURVE_POINTS)
        curve = curve[::step] + ([curve[-1]] if (len(curve) - 1) % step else [])
    return [[ts.isoformat(), round(value, 2)] for ts, value in curve]


class _Replay:
    def __init__(self, frames, markets, strategy, config):
        self.markets, self.spec, self.config = markets, strategy.spec, config
        self.limits, self.clamped = resolve_limits(config.profile, config.overrides)
        self.data, all_times = {}, None
        for symbol, frame in frames.items():
            ctx = compute_context(frame)
            long_mask, short_mask = strategy.masks(frame, ctx)
            self.data[symbol] = {
                "frame": frame, "candles": _candles(frame), "long": long_mask.to_numpy(dtype=bool),
                "short": short_mask.to_numpy(dtype=bool), "atr": ctx["atr"].to_numpy(dtype=float),
                "close": frame["close"].to_numpy(dtype=float), "pos": {ts: i for i, ts in enumerate(frame.index)}}
            all_times = frame.index if all_times is None else all_times.union(frame.index)

        keep = np.ones(len(all_times), dtype=bool)
        if config.start is not None:
            keep &= np.asarray(all_times >= config.start)
        if config.end is not None:
            keep &= np.asarray(all_times <= config.end)
        self.timeline = list(all_times[keep])
        if not self.timeline:
            raise BacktestError("No candles fall inside the chosen date range.")

        self.equity = self.peak = self.day_start = float(config.start_equity)
        self.day, self.streak = None, 0
        self.halted_at, self.halt_reason = None, ""
        self.positions, self.orders, self.trades = [], {}, []
        self.rejections, self.cancelled, self.curve = Counter(), Counter(), []

    def spread(self, market):
        return self.config.spread_pct.get(market, 0.02)

    def state(self):
        return AccountState(equity=self.equity, peak_equity=self.peak, day_start_equity=self.day_start,
                            consecutive_losses=self.streak, kill_switch=self.halted_at is not None,
                            kill_reason=self.halt_reason)

    def exposures(self):
        items = [PositionExposure(p["symbol"], p["market"], p["side"], p["risk"]) for p in self.positions]
        items += [PositionExposure(o["symbol"], o["market"], o["side"], o["risk"]) for o in self.orders.values()]
        return items

    def count_rejection(self, verdict):
        name = next((c["name"] for c in verdict["checks"] if c["result"] == "fail"), "other")
        self.rejections[name] += 1

    def close_due(self, ts):
        for p in sorted((p for p in self.positions if p["exit_time"] <= ts), key=lambda p: p["exit_time"]):
            self.positions.remove(p)
            self.equity += p["pnl"]
            self.peak = max(self.peak, self.equity)
            self.streak = self.streak + 1 if p["pnl"] < 0 else 0 if p["pnl"] > 0 else self.streak
            self.trades.append(p)
            drawdown = (self.peak - self.equity) / self.peak * 100 if self.peak > 0 else 0.0
            if self.halted_at is None and drawdown >= self.limits.max_drawdown_pct:
                self.halted_at = ts
                self.halt_reason = f"Maximum drawdown reached ({drawdown:.1f}%)."

    def fill_orders(self, ts):
        for symbol in [s for s, o in self.orders.items() if o["fill_ts"] == ts]:
            order = self.orders.pop(symbol)
            verdict = evaluate_trade(symbol, order["market"], order["side"], order["entry"], order["stop"],
                                     self.state(), self.limits, self.exposures())
            if not verdict["approved"]:
                self.cancelled["risk"] += 1
                self.count_rejection(verdict)
                continue
            sizing = verdict["sizing"]
            candles = self.data[symbol]["candles"]
            i = self.data[symbol]["pos"][ts]
            future = candles[i:i + self.config.max_candles + 2]
            result = simulate_position(
                symbol=symbol, market=order["market"], side=order["side"], stop=order["stop"],
                target=order["target"], units=sizing["units"], approved_at=ts, candles=future,
                now=ts + timedelta(days=30), spread_pct=self.spread(order["market"]),
                fill_window_hours=self.config.fill_window_hours, max_candles=self.config.max_candles,
                candle_seconds=self.config.candle_seconds)

            state = result["state"]
            if state == "cancelled":
                self.cancelled["gap"] += 1
                continue
            if state in ("expired", "waiting"):
                self.cancelled["no_data"] += 1
                continue
            if state == "open":  # the data ends before the trade does: close it at the last price
                last = future[-1]
                result = {**result,
                          **close_metrics(symbol, order["market"], order["side"], sizing["units"],
                                          result["fill_price"], result["open_price"], order["stop"], last.close),
                          "exit_price": last.close, "exit_reason": "end_of_data",
                          "exit_time": last.timestamp + timedelta(seconds=self.config.candle_seconds)}
            self.positions.append({
                "symbol": symbol, "market": order["market"], "side": order["side"], "units": sizing["units"],
                "lots": sizing["lots"], "risk": sizing["risk_amount"], "planned_entry": order["entry"],
                "stop": order["stop"], "target": order["target"], "fill_time": result["fill_time"],
                "fill_price": result["fill_price"], "exit_time": result["exit_time"],
                "exit_price": result["exit_price"], "exit_reason": result["exit_reason"], "pnl": result["pnl"],
                "r_multiple": result["r_multiple"], "spread_cost": result["spread_cost"],
                "bars_held": result["bars_held"]})

    def new_signals(self, ts):
        for symbol, d in self.data.items():
            i = d["pos"].get(ts)
            if i is None or d["long"][i] == d["short"][i]:
                continue
            if symbol in self.orders or any(p["symbol"] == symbol for p in self.positions):
                self.rejections["already_active"] += 1
                continue
            atr = d["atr"][i]
            if i + 1 >= len(d["candles"]) or not np.isfinite(atr) or atr <= 0:
                continue
            side, s = ("long", 1) if d["long"][i] else ("short", -1)
            entry = float(d["close"][i])
            risk_distance = self.spec.stop_mult * atr
            stop, target = entry - s * risk_distance, entry + s * self.spec.target_rr * risk_distance
            verdict = evaluate_trade(symbol, self.markets[symbol], side, entry, stop, self.state(),
                                     self.limits, self.exposures())
            if not verdict["approved"]:
                self.count_rejection(verdict)
                continue
            self.orders[symbol] = {"symbol": symbol, "market": self.markets[symbol], "side": side, "entry": entry,
                                   "stop": stop, "target": target, "risk": verdict["sizing"]["risk_amount"],
                                   "fill_ts": d["frame"].index[i + 1]}

    def run(self):
        for ts in self.timeline:
            if self.day != ts.date():
                self.day, self.day_start = ts.date(), self.equity
            self.close_due(ts)       # exits that happened before this candle opened
            self.fill_orders(ts)     # orders fill at this candle's open
            self.close_due(ts)       # a fill can also exit within the same candle
            self.new_signals(ts)     # signals on this candle's close
            self.curve.append((ts, self.equity))
        self.close_due(self.timeline[-1] + timedelta(days=3650))  # follow open trades to their exit
        self.curve.append((self.timeline[-1], self.equity))

        trades = sorted(self.trades, key=lambda p: p["exit_time"])
        metrics = compute_metrics(trades, [value for _, value in self.curve], self.config.start_equity)
        iso = lambda ts: ts.isoformat()  # noqa: E731
        return {
            "kind": "replay",
            "strategy": {"key": self.spec.key, "variant": self.spec.variant, "name": self.spec.name,
                         "stop_mult": self.spec.stop_mult, "target_rr": self.spec.target_rr,
                         "horizon": self.spec.horizon, "params": self.spec.params},
            "config": {"start_equity": self.config.start_equity, "profile": self.config.profile,
                       "overrides": self.config.overrides, "spread_pct": self.config.spread_pct,
                       "max_candles": self.config.max_candles},
            "limits": {k: getattr(self.limits, k) for k in self.limits.__dataclass_fields__},
            "instruments": sorted(self.data),
            "period": {"start": iso(self.timeline[0]), "end": iso(self.timeline[-1])},
            "metrics": metrics,
            "monte_carlo": monte_carlo([t["r_multiple"] for t in trades], self.limits.risk_per_trade_pct / 100),
            "curve": _downsample(self.curve),
            "trade_count": len(trades),
            "trades": [{"symbol": t["symbol"], "side": t["side"], "units": round(t["units"], 4), "lots": t["lots"],
                        "fill_time": iso(t["fill_time"]), "fill_price": round(t["fill_price"], 6),
                        "exit_time": iso(t["exit_time"]), "exit_price": round(t["exit_price"], 6),
                        "exit_reason": t["exit_reason"], "pnl": round(t["pnl"], 2),
                        "r_multiple": None if t["r_multiple"] is None else round(t["r_multiple"], 3),
                        "spread_cost": round(t["spread_cost"], 2), "bars_held": t["bars_held"]}
                       for t in trades[-MAX_TRADES_STORED:]],
            "rejections": dict(self.rejections), "cancelled": dict(self.cancelled),
            "halted_at": None if self.halted_at is None else iso(self.halted_at),
            "halt_reason": self.halt_reason, "notes": NOTES,
        }


def run_backtest(frames, markets, strategy, config):
    """Replay a strategy over history through the risk engine and the paper-trading fill rules."""
    if not frames:
        raise BacktestError("There are no candles to replay.")
    return _Replay(frames, markets, strategy, config).run()