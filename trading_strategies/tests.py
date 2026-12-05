from django.test import TestCase

# Create your tests here.
from io import StringIO
from unittest.mock import patch

import numpy as np
import pandas as pd
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings

from ai_chatbot.parser import parse
from central_intelligence.decision import decide
from central_intelligence.report import build_report
from central_intelligence.test_decision_helpers import NOW, make_evidence
from central_intelligence.test_report import find
from market_data.models import Instrument
from prediction_engine.tests import YAHOO, store_candles, synthetic_ohlcv
from technical_analysis.tests import MOCK_ONLY

from .context import regime_of
from .evaluation import cluster_stats, evaluate_strategy, slice_stability
from .models import StrategyVersion
from .service import current_setups, evaluate_and_register, validated_variants
from .simulate import simulate_trades
from .strategies import SPECS, BollingerReversion, SqueezeBreakout, Strategy, StrategySpec, TrendPullback


def spec(key, variant):
    return next(s for s in SPECS if s.key == key and s.variant == variant)


def flat_frame(cells=None, n=10):
    index = pd.date_range("2026-01-05", periods=n, freq="1h", tz="UTC")
    df = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0}, index=index)
    for (column, position), value in (cells or {}).items():
        df.iloc[position, df.columns.get_loc(column)] = value
    return df


def fires(df, *positions):
    mask = pd.Series(False, index=df.index)
    mask.iloc[list(positions)] = True
    return mask


class SimulateTests(SimpleTestCase):
    def run_sim(self, df, long_positions, short_positions=(), horizon=24, cost=0.05):
        atr = pd.Series(1.0, index=df.index)
        return simulate_trades(df, atr, fires(df, *long_positions), fires(df, *short_positions),
                               stop_mult=1.5, target_rr=2.0, horizon=horizon, cost_r=cost)

    def test_target_stop_timeout_and_the_same_candle_rule(self):
        target = self.run_sim(flat_frame(**{("high", 2): 103.2}), [0])[0]
        self.assertEqual((target["outcome"], target["r_gross"], target["r_net"]), ("target", 2.0, 1.95))
        self.assertEqual(target["exit_time"], flat_frame().index[2])

        stop = self.run_sim(flat_frame(**{("low", 1): 98.4}), [0])[0]
        self.assertEqual((stop["outcome"], stop["r_gross"]), ("stop", -1.0))

        timeout = self.run_sim(flat_frame(**{("close", 3): 100.75}), [0], horizon=3)[0]
        self.assertEqual(timeout["outcome"], "timeout")
        self.assertAlmostEqual(timeout["r_gross"], 0.5)

        both = self.run_sim(flat_frame(**{("high", 1): 104.0, ("low", 1): 98.0}), [0])[0]
        self.assertEqual(both["outcome"], "stop")

        short = self.run_sim(flat_frame(**{("low", 2): 96.8}), [], [0])[0]
        self.assertEqual((short["side"], short["outcome"], short["r_gross"]), ("short", "target", 2.0))

    def test_only_one_trade_is_open_at_a_time(self):
        df = flat_frame(**{("high", 2): 103.2, ("high", 5): 103.2})
        trades = self.run_sim(df, [0, 1, 2, 3, 4, 5])
        self.assertEqual([(t["entry_time"], t["exit_time"]) for t in trades],
                         [(df.index[0], df.index[2]), (df.index[3], df.index[5])])

    def test_trades_that_cannot_finish_inside_the_data_are_dropped(self):
        self.assertEqual(self.run_sim(flat_frame(), [8], horizon=5), [])


class RegimeTests(SimpleTestCase):
    def test_regime_classification(self):
        self.assertEqual(regime_of(30, 1.0, 50), "trending")
        self.assertEqual(regime_of(18, 1.0, 50), "ranging")
        self.assertEqual(regime_of(22, 1.0, 50), "transition")
        self.assertEqual(regime_of(20, 1.0, 10), "compression")
        self.assertEqual(regime_of(30, 1.8, 50), "volatile")   # volatility overrides the trend
        self.assertEqual(regime_of(30, 1.0, 10), "trending")   # compression needs ADX below 25
        self.assertEqual(regime_of(float("nan"), 1.0, 10), "unknown")


class MaskTests(SimpleTestCase):
    @staticmethod
    def two_rows(**ctx_columns):
        index = pd.date_range("2026-01-05", periods=2, freq="1h", tz="UTC")
        return index, pd.DataFrame(ctx_columns, index=index)

    def test_trend_pullback_default_versus_strict(self):
        index, ctx = self.two_rows(ema20=[100.0, 100.0], ema50=[99.0, 99.0], adx=[22.0, 22.0],
                                   plus_di=[30.0, 30.0], minus_di=[15.0, 15.0])
        df = pd.DataFrame({"open": 100.1, "high": 101.0, "low": 99.8, "close": 100.5}, index=index)
        long_default, short_default = TrendPullback(spec("trend_pullback", "default")).masks(df, ctx)
        long_strict, _ = TrendPullback(spec("trend_pullback", "strict")).masks(df, ctx)
        self.assertTrue(long_default.iloc[0])
        self.assertFalse(short_default.iloc[0])
        self.assertFalse(long_strict.iloc[0])  # ADX 22 is below the strict minimum of 25

        ctx["adx"] = 30.0
        self.assertTrue(TrendPullback(spec("trend_pullback", "strict")).masks(df, ctx)[0].iloc[0])

    def test_breakout_default_versus_strict(self):
        index, ctx = self.two_rows(bw_pct=[20.0, 50.0], don_high=[100.0, 100.0], don_low=[99.0, 99.0])
        df = pd.DataFrame({"open": 100.0, "high": 102.0, "low": 98.0, "close": [100.0, 101.0]}, index=index)
        long_default, _ = SqueezeBreakout(spec("breakout", "default")).masks(df, ctx)
        long_strict, _ = SqueezeBreakout(spec("breakout", "strict")).masks(df, ctx)
        self.assertTrue(long_default.iloc[1])    # compression of 20% was within the default 30%
        self.assertFalse(long_strict.iloc[1])    # but not within the strict 15%
        self.assertFalse(long_default.iloc[0])   # no previous candle to have been squeezed

        df["close"] = [100.0, 98.5]
        _, short_default = SqueezeBreakout(spec("breakout", "default")).masks(df, ctx)
        self.assertTrue(short_default.iloc[1])

    def test_mean_reversion_default_versus_strict(self):
        index, ctx = self.two_rows(adx=[17.0, 17.0], bb_lower=[99.0, 99.0], bb_upper=[101.0, 101.0], rsi=[28.0, 72.0])
        df = pd.DataFrame({"open": 100.0, "high": 102.0, "low": 98.0, "close": [98.5, 101.5]}, index=index)
        long_default, short_default = BollingerReversion(spec("mean_reversion", "default")).masks(df, ctx)
        long_strict, short_strict = BollingerReversion(spec("mean_reversion", "strict")).masks(df, ctx)
        self.assertTrue(long_default.iloc[0])
        self.assertTrue(short_default.iloc[1])
        self.assertFalse(long_strict.iloc[0])    # ADX 17 is not below 15, and RSI 28 is not below 25
        self.assertFalse(short_strict.iloc[1])


class StatsTests(SimpleTestCase):
    def test_cluster_stats(self):
        times = pd.to_datetime(["2026-01-05 01:00", "2026-01-05 02:00", "2026-01-06 01:00", "2026-01-06 02:00"], utc=True)
        trades = pd.DataFrame({"entry_time": times, "outcome": ["target", "stop", "target", "stop"],
                               "r_net": [2.0, -1.0, 2.0, -1.0]})
        stats = cluster_stats(trades, target_rr=2.0, cost_r=0.0)
        self.assertEqual((stats["trades"], stats["hit_rate"], stats["total_r"]), (4, 0.5, 2.0))
        self.assertAlmostEqual(stats["mean_r"], 0.5)
        self.assertAlmostEqual(stats["break_even_hit_rate"], 1 / 3)
        # each day sums to zero around the mean of 0.5, so the clustered standard error is 0
        self.assertAlmostEqual(stats["se"], 0.0)
        self.assertIsNone(stats["t_stat"])

        empty = cluster_stats(trades.iloc[0:0], 2.0, 0.05)
        self.assertEqual((empty["trades"], empty["mean_r"]), (0, None))

    def test_slice_stability(self):
        times = pd.date_range("2026-01-01", periods=100, freq="1D", tz="UTC")
        r = [1.0] * 60 + [-1.0] * 40
        trades = pd.DataFrame({"entry_time": times, "r_net": r, "outcome": "target"})
        result = slice_stability(trades, times[0], times[-1], n_slices=5, min_trades=10)
        self.assertEqual(result["eligible"], 5)
        self.assertAlmostEqual(result["positive_share"], 0.6)
        self.assertEqual(sum(s["trades"] for s in result["slices"]), 100)


class AlwaysLong(Strategy):
    """A test strategy that goes long whenever the short EMA is above the long EMA."""

    def __init__(self):
        super().__init__(StrategySpec("always_long", "default", "Always long", "test", ("trending",), 1.5, 2.0, 24))

    def masks(self, df, ctx):
        return (ctx["ema20"] > ctx["ema50"]).fillna(False), pd.Series(False, index=df.index)


def drift_frame(drift, seed, n=3000, sigma=0.001):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(drift, sigma, n)))
    prev = np.concatenate([[100.0], close[:-1]])
    spread = np.abs(rng.normal(0, sigma / 2, n))
    index = pd.date_range("2026-01-01", periods=n, freq="1h", tz="UTC")
    return pd.DataFrame({"open": prev, "high": np.maximum(prev, close) * (1 + spread),
                         "low": np.minimum(prev, close) * (1 - spread), "close": close, "volume": 100.0}, index=index)


class EvaluationTests(SimpleTestCase):
    def frames(self, drift):
        return {name: drift_frame(drift, seed) for name, seed in (("A", 1), ("B", 2), ("C", 3))}

    def test_a_real_edge_is_validated(self):
        result = evaluate_strategy(AlwaysLong(), self.frames(0.0004), cost_r=0.05)
        self.assertEqual(result["status"], "validated", result["reason"])
        self.assertGreater(result["dev"]["mean_r"], 0.8)
        self.assertGreaterEqual(result["holdout"]["trades"], 40)

    def test_no_edge_is_rejected_and_the_holdout_is_left_alone(self):
        result = evaluate_strategy(AlwaysLong(), self.frames(0.0), cost_r=0.05)
        self.assertEqual(result["status"], "rejected")
        self.assertIn("development screen", result["reason"])
        self.assertIsNone(result["holdout"])


class RegistryTests(TestCase):
    def test_evaluate_and_register_saves_a_version(self):
        frames = {"A": drift_frame(0.0004, 1), "B": drift_frame(0.0004, 2), "C": drift_frame(0.0004, 3)}
        version = evaluate_and_register(AlwaysLong(), frames, {"A": "forex", "B": "forex", "C": "stocks"})
        self.assertEqual((version.key, version.status), ("always_long", "validated"))
        self.assertEqual(version.instruments, ["A", "B", "C"])
        self.assertGreater(version.dev_trades, 150)
        self.assertGreater(version.holdout_trades, 0)
        self.assertIn("forex", version.metrics["by_market"])
        self.assertEqual(StrategyVersion.objects.count(), 1)

    def test_validated_variants_uses_the_newest_evaluation(self):
        def make(key, variant, status):
            return StrategyVersion.objects.create(key=key, variant=variant, name=key, status=status,
                                                  stop_mult=1.5, target_rr=2.0, horizon=24)
        make("trend_pullback", "default", "validated")
        make("trend_pullback", "default", "rejected")   # newer, so the strategy is no longer validated
        make("breakout", "default", "validated")
        self.assertEqual(validated_variants(), {("breakout", "default")})

    def test_current_setups_flags_regime_fit_and_validation(self):
        class Fires(Strategy):
            def __init__(self, regimes):
                super().__init__(StrategySpec("fires", "default", "Always fires", "test", regimes, 1.5, 2.0, 24))

            def masks(self, df, ctx):
                return pd.Series(True, index=df.index), pd.Series(False, index=df.index)

        frame = synthetic_ohlcv(320)
        everywhere = ("trending", "ranging", "compression", "volatile", "transition", "unknown")
        result = current_setups(frame, strategies=[Fires(everywhere), Fires(())], validated={("fires", "default")})
        self.assertIn(result["regime"], everywhere)
        self.assertEqual([(s["fits_regime"], s["validated"], s["side"]) for s in result["setups"]],
                         [(True, True, "long"), (False, True, "long")])
        self.assertEqual(set(result["metrics"]), {"adx", "atr_ratio", "bw_pct"})


def setup(validated=True, fits=True, side="long", name="Trend pullback", variant="default"):
    return {"key": "trend_pullback", "variant": variant, "name": name, "side": side, "fits_regime": fits,
            "validated": validated, "stop_mult": 1.5, "target_rr": 2.0}


def view(*setups):
    return {"regime": "trending", "metrics": {"adx": 31.2, "atr_ratio": 1.1, "bw_pct": 55.0},
            "suited": ["Trend pullback"], "setups": list(setups)}


class DecisionIntegrationTests(SimpleTestCase):
    def test_a_validated_active_strategy_adds_a_criterion(self):
        evidence = make_evidence()
        evidence["strategy_view"] = view(setup())
        result = decide(evidence, now=NOW)
        check = next(c for c in result["checklist"] if c["name"] == "strategy_fit")
        self.assertEqual(check["result"], "pass")
        self.assertIn("validated strategy Trend pullback", check["note"])
        self.assertAlmostEqual(result["evidence"]["score"], 1.0)

    def test_unvalidated_or_unsuited_strategies_carry_no_weight(self):
        evidence = make_evidence()
        evidence["strategy_view"] = view(setup(validated=False))
        result = decide(evidence, now=NOW)
        self.assertNotIn("strategy_fit", [c["name"] for c in result["checklist"]])
        self.assertTrue(any("unvalidated" in n for n in result["not_assessed"]))

        for ignored in (setup(fits=False), setup(side="short")):
            evidence["strategy_view"] = view(ignored)
            self.assertNotIn("strategy_fit", [c["name"] for c in decide(evidence, now=NOW)["checklist"]])

    def test_the_report_shows_the_regime_and_every_setup(self):
        evidence = make_evidence()
        evidence["strategy_view"] = view(setup(), setup(validated=False, variant="strict"),
                                         setup(fits=False, variant="other"))
        report = build_report(decide(evidence, now=NOW), evidence)
        self.assertIn("trending (ADX 31.2", find(report, "strategy", "Market regime")["value"])
        self.assertEqual(find(report, "strategy", "Trend pullback (default)")["stance"], "supports")
        self.assertEqual(find(report, "strategy", "Trend pullback (strict)")["stance"], "info")
        self.assertEqual(find(report, "strategy", "Trend pullback (other)")["stance"], "caution")


CATALOG = [("EURUSD", "Euro / US Dollar", "forex"), ("BTCUSD", "Bitcoin", "crypto")]


class ChatParserTests(SimpleTestCase):
    def test_strategy_intents(self):
        self.assertEqual(parse("Which strategy has performed best?", CATALOG).intent, "strategy_report")
        fit = parse("Which strategy suits EUR/USD now?", CATALOG)
        self.assertEqual((fit.intent, fit.instruments), ("strategy_fit", ["EURUSD"]))
        self.assertEqual(parse("Review my trading strategy", CATALOG).intent, "review")
        self.assertEqual(parse("Continue with the strategy we discussed last week", CATALOG).intent, "memory_recall")


@override_settings(MARKET_DATA=MOCK_ONLY, CHATBOT={"RESPONDER": "rule"})
class ChatIntegrationTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user("tester", "tester@example.com", "a-long-test-password-1")
        Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")
        self.client.force_login(user)

    def say(self, text):
        return self.client.post("/api/chat/message/", {"text": text}, content_type="application/json") \
            .json()["reply"]["content"]

    def test_strategy_report_empty_and_populated(self):
        self.assertIn("evaluate_strategies", self.say("Which strategy has performed best?"))
        StrategyVersion.objects.create(
            key="trend_pullback", variant="default", name="Trend pullback", status="validated",
            reason="Passed the development screen and the hold-out.", stop_mult=1.5, target_rr=2.0, horizon=24,
            dev_trades=412, metrics={"dev": {"hit_rate": 0.41, "break_even_hit_rate": 0.35, "mean_r": 0.12, "t_stat": 3.1}})
        reply = self.say("Which strategy has performed best?")
        self.assertIn("Trend pullback (default): VALIDATED", reply)
        self.assertIn("412 trades", reply)
        self.assertIn("break-even 35.0%", reply)

    def test_strategy_fit(self):
        with patch("ai_chatbot.handlers.strategy_view", return_value=view(setup(validated=False))):
            reply = self.say("Which strategy suits EUR/USD now?")
        self.assertIn("Regime: trending (ADX 31.2", reply)
        self.assertIn("Trend pullback (default), long: unvalidated", reply)

        with patch("ai_chatbot.handlers.strategy_view", return_value=None):
            self.assertIn("cannot assess strategy fit", self.say("Which strategy suits EUR/USD now?"))


class ApiAndCommandTests(TestCase):
    def test_strategies_api(self):
        user = get_user_model().objects.create_user("tester", "tester@example.com", "a-long-test-password-1")
        StrategyVersion.objects.create(key="breakout", variant="strict", name="Squeeze breakout", status="rejected",
                                       reason="x", stop_mult=1.5, target_rr=2.0, horizon=24, dev_trades=12,
                                       metrics={"dev": {"hit_rate": 0.3, "mean_r": -0.1, "t_stat": -1.0,
                                                        "break_even_hit_rate": 0.35}})
        self.assertEqual(self.client.get("/api/strategies/").status_code, 403)
        self.client.force_login(user)
        body = self.client.get("/api/strategies/").json()
        self.assertEqual(body["attempts"], 1)
        row = body["strategies"][0]
        self.assertEqual((row["key"], row["status"], row["dev_trades"], row["mean_r"]), ("breakout", "rejected", 12, -0.1))

    @override_settings(MARKET_DATA=YAHOO)
    def test_evaluate_strategies_command(self):
        for symbol, seed in (("EURUSD", 1), ("GBPUSD", 2)):
            instrument = Instrument.objects.create(symbol=symbol, name=symbol, market="forex")
            store_candles(instrument, synthetic_ohlcv(700, seed=seed))
        out = StringIO()
        call_command("evaluate_strategies", min_candles=600, only="trend_pullback", stdout=out)
        self.assertEqual(StrategyVersion.objects.count(), 2)  # the default and strict variants
        self.assertTrue(all(v.status in ("validated", "rejected") for v in StrategyVersion.objects.all()))
        self.assertIn("Strategies tried so far: 2", out.getvalue())