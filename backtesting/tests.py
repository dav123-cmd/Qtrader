from django.test import TestCase

# Create your tests here.
import json
from io import StringIO
from unittest.mock import patch

import pandas as pd
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings

from market_data.models import Instrument
from prediction_engine.tests import YAHOO, store_candles, synthetic_ohlcv
from trading_strategies.strategies import Strategy, StrategySpec
from trading_strategies.tests import drift_frame

from .engine import BacktestConfig, BacktestError, compute_metrics, monte_carlo, run_backtest
from .grids import grid_combos
from .jobs import run_backtest_job
from .models import BacktestRun
from .tasks import run_backtest_task
from .walkforward import walk_forward


def flat(cells=None, n=60):
    index = pd.date_range("2026-01-05", periods=n, freq="1h", tz="UTC")
    df = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1.0}, index=index)
    for (column, position), value in (cells or {}).items():
        df.iloc[position, df.columns.get_loc(column)] = value
    return df


class Scripted(Strategy):
    """Fires at fixed candle positions. With flat candles the ATR is exactly 2, so a stop is 3 away."""

    def __init__(self, long_at=(), short_at=()):
        super().__init__(StrategySpec("scripted", "default", "Scripted", "test", ("trending",), 1.5, 2.0, 24))
        self.long_at, self.short_at = set(long_at), set(short_at)

    def masks(self, df, ctx):
        n = len(df)
        return (pd.Series([i in self.long_at for i in range(n)], index=df.index),
                pd.Series([i in self.short_at for i in range(n)], index=df.index))


def replay(frames, strategy, **config):
    settings_ = {"spread_pct": {"stocks": 0.0}, **config}
    return run_backtest(frames, {symbol: "stocks" for symbol in frames}, strategy, BacktestConfig(**settings_))


class EngineTests(SimpleTestCase):
    def test_a_target_trade(self):
        result = replay({"AAA": flat({("high", 22): 107.0})}, Scripted(long_at=[20]))
        trade = result["trades"][0]
        self.assertEqual((trade["symbol"], trade["side"], trade["exit_reason"]), ("AAA", "long", "target"))
        self.assertEqual((trade["units"], trade["fill_price"], trade["exit_price"], trade["pnl"], trade["r_multiple"]),
                         (33.0, 100.0, 106.0, 198.0, 2.0))
        self.assertEqual(trade["fill_time"], flat().index[21].isoformat())  # the candle after the signal
        self.assertEqual(result["metrics"]["final_equity"], 10198.0)

    def test_a_stop_trade_and_the_loss_streak(self):
        result = replay({"AAA": flat({("low", 22): 96.0})}, Scripted(long_at=[20]))
        trade = result["trades"][0]
        self.assertEqual((trade["exit_reason"], trade["exit_price"], trade["pnl"], trade["r_multiple"]),
                         ("stop", 97.0, -99.0, -1.0))
        self.assertEqual(result["metrics"]["final_equity"], 9901.0)
        self.assertEqual(result["metrics"]["longest_losing_streak"], 1)

    def test_fills_use_the_next_open_plus_the_spread(self):
        result = replay({"AAA": flat({("high", 22): 107.0})}, Scripted(long_at=[20]), spread_pct={"stocks": 0.5})
        trade = result["trades"][0]
        self.assertEqual(trade["fill_price"], 100.5)
        self.assertEqual((trade["pnl"], trade["spread_cost"]), (181.5, 16.5))
        self.assertAlmostEqual(trade["r_multiple"], 1.571, places=3)

    def test_one_position_per_instrument(self):
        result = replay({"AAA": flat()}, Scripted(long_at=[20, 21, 22]))
        self.assertEqual(result["rejections"], {"already_active": 2})
        self.assertEqual(result["metrics"]["trades"], 1)
        self.assertEqual((result["trades"][0]["exit_reason"], result["trades"][0]["pnl"]), ("timeout", 0.0))

    def test_the_risk_engine_limits_apply_across_instruments(self):
        result = replay({"AAA": flat(), "BBB": flat()}, Scripted(long_at=[20]), overrides={"max_open_positions": 1})
        self.assertEqual(result["rejections"], {"open_positions": 1})
        self.assertEqual([t["symbol"] for t in result["trades"]], ["AAA"])

    def test_the_drawdown_breaker_halts_trading(self):
        result = replay({"AAA": flat({("low", 22): 96.0})}, Scripted(long_at=[20, 30]),
                        overrides={"max_drawdown_pct": 0.5})
        self.assertIsNotNone(result["halted_at"])
        self.assertIn("drawdown", result["halt_reason"])
        self.assertEqual(result["rejections"], {"emergency_stop": 1})
        self.assertEqual(result["metrics"]["trades"], 1)

    def test_an_order_is_cancelled_when_the_open_is_beyond_the_target(self):
        cells = {("open", 21): 107.0, ("high", 21): 108.0, ("close", 21): 107.0}
        result = replay({"AAA": flat(cells)}, Scripted(long_at=[20]))
        self.assertEqual(result["cancelled"], {"gap": 1})
        self.assertEqual(result["metrics"]["trades"], 0)

    def test_a_time_exit(self):
        result = replay({"AAA": flat({("close", 23): 101.0})}, Scripted(long_at=[20]), max_candles=3)
        trade = result["trades"][0]
        self.assertEqual((trade["exit_reason"], trade["exit_price"], trade["pnl"]), ("timeout", 101.0, 33.0))
        self.assertAlmostEqual(trade["r_multiple"], 0.333, places=3)

    def test_a_trade_still_open_when_the_data_ends(self):
        result = replay({"AAA": flat(n=24)}, Scripted(long_at=[20]))
        trade = result["trades"][0]
        self.assertEqual((trade["exit_reason"], trade["pnl"]), ("end_of_data", 0.0))

    def test_accounting_identities_hold(self):
        cells = {("high", 22): 107.0, ("high", 37): 105.0}
        result = replay({"AAA": flat(cells)}, Scripted(long_at=[20, 50], short_at=[35]))
        trades = result["trades"]
        self.assertEqual([t["side"] for t in trades], ["long", "short", "long"])
        self.assertEqual([t["exit_reason"] for t in trades], ["target", "stop", "timeout"])

        pnls = [t["pnl"] for t in trades]
        self.assertAlmostEqual(result["metrics"]["final_equity"], 10000 + sum(pnls), delta=0.05)
        wins, losses = sum(p for p in pnls if p > 0), -sum(p for p in pnls if p < 0)
        self.assertAlmostEqual(result["metrics"]["profit_factor"], wins / losses, delta=0.05)
        self.assertAlmostEqual(result["metrics"]["win_rate"], 1 / 3, places=3)

        values, peak, worst = [v for _, v in result["curve"]], 10000.0, 0.0
        for value in values:
            peak = max(peak, value)
            worst = max(worst, (peak - value) / peak * 100)
        self.assertAlmostEqual(result["metrics"]["max_drawdown_pct"], worst, delta=0.01)

    def test_a_date_range_that_excludes_everything_is_an_error(self):
        with self.assertRaisesMessage(BacktestError, "No candles fall inside"):
            replay({"AAA": flat()}, Scripted(), start=pd.Timestamp("2030-01-01", tz="UTC"))


class MetricsTests(SimpleTestCase):
    def test_compute_metrics(self):
        times = pd.date_range("2026-01-05", periods=4, freq="1D", tz="UTC")
        trades = [{"pnl": p, "r_multiple": r, "bars_held": 5, "fill_time": t, "spread_cost": 1.0}
                  for p, r, t in zip([100, -50, -50, 200], [2.0, -1.0, -1.0, 2.0], times)]
        m = compute_metrics(trades, [10000, 10100, 10050, 10000, 10200], 10000)
        self.assertEqual((m["trades"], m["win_rate"], m["profit_factor"], m["expectancy_r"]), (4, 0.5, 3.0, 0.5))
        self.assertEqual((m["total_return_pct"], m["max_drawdown_pct"]), (2.0, 0.99))
        self.assertEqual((m["longest_losing_streak"], m["best_trade"], m["worst_trade"], m["total_spread_cost"]),
                         (2, 200, -50, 4.0))
        empty = compute_metrics([], [], 10000)
        self.assertEqual((empty["trades"], empty["win_rate"], empty["final_equity"]), (0, None, 10000.0))

    def test_monte_carlo_is_deterministic_when_every_trade_is_the_same(self):
        mc = monte_carlo([1.0] * 50, 0.01)
        self.assertAlmostEqual(mc["final_return_pct"]["p50"], (1.01 ** 50 - 1) * 100, places=3)
        self.assertEqual(mc["final_return_pct"]["p5"], mc["final_return_pct"]["p95"])
        self.assertEqual(mc["max_drawdown_pct"]["p95"], 0.0)

    def test_monte_carlo_spread_and_minimum(self):
        mc = monte_carlo([2.0, -1.0, -1.0] * 10, 0.01)
        self.assertEqual(mc["trades"], 30)
        self.assertLessEqual(mc["final_return_pct"]["p5"], mc["final_return_pct"]["p50"])
        self.assertLessEqual(mc["final_return_pct"]["p50"], mc["final_return_pct"]["p95"])
        self.assertGreater(mc["max_drawdown_pct"]["p95"], 0)
        self.assertEqual(mc, monte_carlo([2.0, -1.0, -1.0] * 10, 0.01))  # same seed, same answer
        self.assertIsNone(monte_carlo([1.0] * 10, 0.01))


class ThresholdLong(Strategy):
    def __init__(self, params):
        super().__init__(StrategySpec("threshold_long", "wf", "Threshold long", "test", ("trending",),
                                      1.5, 2.0, 24, dict(params)))

    def masks(self, df, ctx):
        fires = ((ctx["ema20"] > ctx["ema50"]) & (ctx["adx"] >= self.spec.params["min_adx"])).fillna(False)
        return fires, pd.Series(False, index=df.index)


GRID = {"min_adx": [0, 1000]}  # 1000 never fires, so only the first set can ever trade


def drift_frames(drift):
    return {name: drift_frame(drift, seed) for name, seed in (("A", 1), ("B", 2), ("C", 3))}


class WalkForwardTests(SimpleTestCase):
    def test_a_real_edge_is_found_and_survives_out_of_sample(self):
        result = walk_forward(drift_frames(0.0004), ThresholdLong, GRID, train_candles=1000, test_candles=500)
        self.assertEqual(len(result["folds"]), 4)
        self.assertTrue(all(f["chosen"] == {"min_adx": 0} for f in result["folds"]))
        self.assertEqual(result["verdict"], "promising", result["problems"])
        self.assertGreaterEqual(result["oos"]["trades"], 100)
        self.assertEqual((result["positive_folds"], result["folds_with_trades"]), (4, 4))
        self.assertEqual(result["parameter_choices"], {json.dumps({"min_adx": 0}, sort_keys=True): 4})
        self.assertGreater(result["efficiency"], 0)

    def test_no_edge_is_not_promising(self):
        result = walk_forward(drift_frames(0.0), ThresholdLong, GRID, train_candles=1000, test_candles=500)
        self.assertEqual(result["verdict"], "no robust edge")
        self.assertTrue(any("not positive" in p for p in result["problems"]))

    def test_too_little_history_is_refused(self):
        frames = {"A": drift_frame(0.0004, 1, n=500)}
        with self.assertRaisesMessage(BacktestError, "Not enough history"):
            walk_forward(frames, ThresholdLong, GRID, train_candles=1000, test_candles=500)

    def test_grid_expansion_is_sorted_and_complete(self):
        self.assertEqual(grid_combos({"b": [1, 2], "a": [10]}), [{"a": 10, "b": 1}, {"a": 10, "b": 2}])


def make_user(name="tester"):
    return get_user_model().objects.create_user(name, f"{name}@example.com", "a-long-test-password-1")


def store_forex(count=2, candles=700):
    for symbol, seed in (("EURUSD", 1), ("GBPUSD", 2))[:count]:
        instrument = Instrument.objects.create(symbol=symbol, name=symbol, market="forex")
        store_candles(instrument, synthetic_ohlcv(candles, seed=seed))


@override_settings(MARKET_DATA=YAHOO)
class JobTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def make_run(self, kind="replay", **config):
        base = {"strategy": "trend_pullback", "variant": "default", "profile": "moderate", "start_equity": 10000,
                "min_candles": 600, "train_candles": 300, "test_candles": 100, "cost_r": 0.05}
        return BacktestRun.objects.create(user=self.user, kind=kind, strategy="trend_pullback", config={**base, **config})

    def test_a_replay_job_completes_and_stores_its_results(self):
        store_forex()
        run = run_backtest_job(self.make_run())
        self.assertEqual((run.status, run.error), ("completed", ""))
        for key in ("metrics", "curve", "trades", "monte_carlo", "rejections", "notes"):
            self.assertIn(key, run.results)
        self.assertEqual(run.results["instruments"], ["EURUSD", "GBPUSD"])
        self.assertIsNotNone(run.finished_at)
        json.dumps(run.results)  # everything stored is JSON-safe
        self.assertTrue(self.user.notifications.filter(title__startswith="Backtest completed").exists())

    def test_a_walk_forward_job_completes(self):
        store_forex()
        run = run_backtest_job(self.make_run(kind="walk_forward"))
        self.assertEqual(run.status, "completed", run.error)
        self.assertEqual(run.results["kind"], "walk_forward")
        self.assertEqual(len(run.results["folds"]), 4)
        self.assertIn(run.results["verdict"], ("promising", "no robust edge"))

    def test_a_job_with_no_data_fails_cleanly(self):
        run = run_backtest_job(self.make_run())
        self.assertEqual(run.status, "failed")
        self.assertIn("No instrument has enough stored real candles", run.error)

        store_forex(candles=700)
        short = run_backtest_job(self.make_run(kind="walk_forward", train_candles=2000))
        self.assertEqual(short.status, "failed")
        self.assertIn("Not enough history", short.error)


class ApiTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def post(self, data):
        return self.client.post("/api/backtests/", data, content_type="application/json")

    def test_strategies_endpoint_and_login(self):
        self.assertEqual(self.client.get("/api/backtests/strategies/").status_code, 403)
        self.client.force_login(self.user)
        body = self.client.get("/api/backtests/strategies/").json()
        self.assertEqual({s["key"] for s in body["strategies"]}, {"trend_pullback", "breakout", "mean_reversion"})
        self.assertIn("moderate", body["profiles"])

    def test_creating_a_run_queues_it_and_validates_input(self):
        self.client.force_login(self.user)
        with patch("backtesting.api.run_backtest_task.apply_async") as queued:
            response = self.post({"kind": "walk_forward", "strategy": "breakout", "train_candles": 500})
        self.assertEqual((response.status_code, response.json()["status"]), (202, "queued"))
        run = BacktestRun.objects.get()
        self.assertEqual((run.kind, run.config["strategy"], run.config["train_candles"]), ("walk_forward", "breakout", 500))
        self.assertEqual(queued.call_args.kwargs["kwargs"], {"run_id": run.id})

        bad = [{"strategy": "nope"}, {"strategy": "breakout", "kind": "other"}, {"strategy": "breakout", "profile": "x"},
               {"strategy": "breakout", "start_equity": 5}, {"strategy": "breakout", "start": "soon"},
               {"strategy": "breakout", "start": "2026-02-01", "end": "2026-01-01"},
               {"strategy": "breakout", "instruments": "EURUSD"}, {"strategy": "breakout", "train_candles": 2.5},
               {"strategy": "breakout", "variant": "wild"}]
        for payload in bad:
            self.assertEqual(self.post(payload).status_code, 400, payload)
        self.assertEqual(BacktestRun.objects.count(), 1)

    def test_an_unreachable_worker_leaves_nothing_behind(self):
        self.client.force_login(self.user)
        with patch("backtesting.api.run_backtest_task.apply_async", side_effect=ConnectionError("no redis")):
            response = self.post({"strategy": "breakout"})
        self.assertEqual(response.status_code, 503)
        self.assertIn("docker compose up -d", response.json()["detail"])
        self.assertEqual(BacktestRun.objects.count(), 0)

    def test_list_and_detail_are_private(self):
        mine = BacktestRun.objects.create(user=self.user, kind="replay", strategy="breakout", status="completed",
                                          results={"metrics": {"total_return_pct": 1.5, "max_drawdown_pct": 2.0, "trades": 9}})
        theirs = BacktestRun.objects.create(user=make_user("other"), kind="replay", strategy="breakout")
        self.client.force_login(self.user)
        listing = self.client.get("/api/backtests/").json()
        self.assertEqual((listing["attempts"], [r["id"] for r in listing["runs"]]), (1, [mine.id]))
        self.assertEqual(listing["runs"][0]["headline"], {"return_pct": 1.5, "max_drawdown_pct": 2.0, "trades": 9})
        detail = self.client.get(f"/api/backtests/{mine.id}/").json()
        self.assertEqual(detail["results"]["metrics"]["trades"], 9)
        self.assertEqual(self.client.get(f"/api/backtests/{theirs.id}/").status_code, 404)


class CeleryAndCommandTests(TestCase):
    def test_the_task_is_registered_on_its_own_queue(self):
        from config.celery import app
        self.assertIn("backtesting.run_backtest", app.tasks)
        self.assertEqual(settings.CELERY_TASK_ROUTES["backtesting.run_backtest"]["queue"], "backtests")

    def test_the_task_runs_a_stored_job(self):
        run = BacktestRun.objects.create(kind="replay", strategy="trend_pullback", config={"strategy": "trend_pullback"})
        self.assertEqual(run_backtest_task.apply(kwargs={"run_id": run.id}).get(), {"run_id": run.id, "status": "failed"})
        self.assertEqual(run_backtest_task.apply(kwargs={"run_id": 99999}).get(), {"run_id": 99999, "status": "missing"})

    @override_settings(MARKET_DATA=YAHOO)
    def test_run_backtest_command(self):
        store_forex()
        out = StringIO()
        call_command("run_backtest", strategy="trend_pullback", min_candles=600, stdout=out)
        self.assertIn("completed", out.getvalue())
        self.assertEqual(BacktestRun.objects.get().kind, "replay")