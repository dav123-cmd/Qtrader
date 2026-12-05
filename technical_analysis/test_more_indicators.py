import json

import numpy as np
import pandas as pd
from django.test import TestCase

from . import indicators as ind
from .engine import analyze_frame
from .tests import make_frame


class MoreIndicatorTests(TestCase):
    def test_stochastic_position_in_range(self):
        rising = make_frame(np.arange(1, 61))
        falling = make_frame(np.arange(60, 0, -1))
        up = ind.stochastic(rising["high"], rising["low"], rising["close"])
        down = ind.stochastic(falling["high"], falling["low"], falling["close"])
        self.assertAlmostEqual(up["k"].iloc[-1], 93.33333, places=4)
        self.assertAlmostEqual(down["k"].iloc[-1], 6.66667, places=4)

    def test_adx_strong_uptrend(self):
        f = make_frame(np.arange(1, 101))
        out = ind.adx(f["high"], f["low"], f["close"])
        self.assertAlmostEqual(out["adx"].iloc[-1], 100.0)
        self.assertAlmostEqual(out["plus_di"].iloc[-1], 50.0)
        self.assertAlmostEqual(out["minus_di"].iloc[-1], 0.0)

    def test_adx_strong_downtrend(self):
        f = make_frame(np.arange(100, 0, -1))
        out = ind.adx(f["high"], f["low"], f["close"])
        self.assertAlmostEqual(out["adx"].iloc[-1], 100.0)
        self.assertAlmostEqual(out["minus_di"].iloc[-1], 50.0)
        self.assertAlmostEqual(out["plus_di"].iloc[-1], 0.0)

    def test_adx_flat_market_is_zero_not_nan(self):
        f = make_frame([100.0] * 60)
        out = ind.adx(f["high"], f["low"], f["close"])
        self.assertFalse(np.isnan(out["adx"].iloc[-1]))
        self.assertEqual(out["adx"].iloc[-1], 0)

    def test_vwap_resets_each_utc_day(self):
        index = pd.date_range("2026-01-01 22:00", periods=4, freq="1h", tz="UTC")
        price = pd.Series([10.0, 20.0, 30.0, 40.0], index=index)
        volume = pd.Series([1.0, 3.0, 1.0, 1.0], index=index)
        out = ind.vwap(price, price, price, volume)
        self.assertAlmostEqual(out.iloc[1], 17.5)   # day 1: (10*1 + 20*3) / 4
        self.assertAlmostEqual(out.iloc[2], 30.0)   # day 2 starts fresh
        self.assertAlmostEqual(out.iloc[3], 35.0)

    def test_vwap_without_volume_is_nan(self):
        f = make_frame([100.0] * 5)
        out = ind.vwap(f["high"], f["low"], f["close"], pd.Series(0.0, index=f.index))
        self.assertTrue(out.isna().all())

    def test_ichimoku(self):
        flat = make_frame([100.0] * 100)
        out = ind.ichimoku(flat["high"], flat["low"], flat["close"])
        for column in ("tenkan", "kijun", "senkou_a", "senkou_b"):
            self.assertAlmostEqual(out[column].iloc[-1], 100.0)
        self.assertTrue(np.isnan(out["chikou"].iloc[-1]))

        rising = make_frame(np.arange(1, 101))
        up = ind.ichimoku(rising["high"], rising["low"], rising["close"])
        self.assertGreater(up["tenkan"].iloc[-1], up["kijun"].iloc[-1])

    def test_fibonacci_levels_uptrend_and_downtrend(self):
        up = make_frame(np.linspace(100, 200, 100))
        result = ind.fibonacci_retracement(up["high"], up["low"])
        self.assertEqual(result["direction"], "up")
        self.assertAlmostEqual(result["levels"]["0.5"], 150.0)

        down = make_frame(np.linspace(200, 100, 100))
        result = ind.fibonacci_retracement(down["high"], down["low"])
        self.assertEqual(result["direction"], "down")
        self.assertAlmostEqual(result["levels"]["0.5"], 150.0)

    def test_fibonacci_needs_enough_candles(self):
        f = make_frame(np.arange(1, 51))
        self.assertIsNone(ind.fibonacci_retracement(f["high"], f["low"]))


class MoreEngineTests(TestCase):
    def test_rising_trend_new_signals(self):
        result = analyze_frame(make_frame(np.linspace(100, 200, 300)))
        s = result["signals"]
        self.assertEqual(s["adx_state"], "trending")
        self.assertEqual(s["di_direction"], "bullish")
        self.assertEqual(s["stochastic_state"], "overbought")
        self.assertEqual(s["ichimoku_cloud_position"], "above")
        self.assertEqual(s["ichimoku_tk"], "bullish")
        self.assertEqual(s["vwap_position"], "above")
        self.assertEqual(result["indicators"]["fibonacci"]["direction"], "up")
        self.assertIn("0.618", result["indicators"]["fibonacci"]["levels"])
        self.assertEqual(result["meta"]["warnings"], [])
        json.dumps(result)

    def test_no_volume_adds_note_not_warning(self):
        frame = make_frame(np.linspace(100, 200, 300))
        frame["volume"] = 0.0
        result = analyze_frame(frame)
        self.assertIsNone(result["indicators"]["vwap"])
        self.assertTrue(any("vwap" in note for note in result["meta"]["notes"]))
        self.assertEqual(result["meta"]["warnings"], [])

    def test_daily_timeframe_skips_vwap(self):
        result = analyze_frame(make_frame(np.linspace(100, 200, 300)), timeframe="1d")
        self.assertIsNone(result["indicators"]["vwap"])
        self.assertTrue(result["meta"]["notes"])