from django.test import TestCase

# Create your tests here.
import json

import numpy as np
import pandas as pd
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings

from market_data.models import Instrument

from . import indicators as ind
from .engine import analyze_frame

MOCK_ONLY = {
    "PROVIDERS": {m: "mock" for m in ("forex", "crypto", "stocks", "commodities", "indices")},
    "CACHE_SECONDS": {"1h": 300},
}


def make_frame(closes):
    closes = np.asarray(closes, dtype=float)
    index = pd.date_range("2026-01-01", periods=len(closes), freq="1h", tz="UTC")
    return pd.DataFrame({
        "open": closes, "high": closes + 1, "low": closes - 1,
        "close": closes, "volume": 100.0,
    }, index=index)


class IndicatorTests(TestCase):
    def test_sma(self):
        out = ind.sma(pd.Series([1, 2, 3, 4, 5], dtype=float), 3)
        self.assertTrue(np.isnan(out.iloc[0]) and np.isnan(out.iloc[1]))
        self.assertEqual(list(out.iloc[2:]), [2, 3, 4])

    def test_ema(self):
        out = ind.ema(pd.Series([1, 2, 3, 4, 5], dtype=float), 3)
        self.assertTrue(np.isnan(out.iloc[1]))
        for got, expected in zip(out.iloc[2:], [2.25, 3.125, 4.0625]):
            self.assertAlmostEqual(got, expected)

    def test_rsi_hand_calculated_example(self):
        out = ind.rsi(pd.Series([10, 11, 10, 11], dtype=float), 2)
        self.assertAlmostEqual(out.iloc[2], 50.0)
        self.assertAlmostEqual(out.iloc[3], 75.0)

    def test_rsi_extremes(self):
        self.assertEqual(ind.rsi(pd.Series(np.arange(1, 51, dtype=float))).iloc[-1], 100)
        self.assertEqual(ind.rsi(pd.Series(np.arange(50, 0, -1, dtype=float))).iloc[-1], 0)
        self.assertEqual(ind.rsi(pd.Series([100.0] * 40)).iloc[-1], 50)

    def test_rsi_stays_between_0_and_100(self):
        walk = 100 + np.cumsum(np.random.default_rng(1).normal(size=300))
        out = ind.rsi(pd.Series(walk)).dropna()
        self.assertTrue(((out >= 0) & (out <= 100)).all())

    def test_macd_constant_price_is_zero(self):
        out = ind.macd(pd.Series([100.0] * 60))
        for column in ("macd", "signal", "histogram"):
            self.assertAlmostEqual(out[column].iloc[-1], 0.0)

    def test_macd_rising_price_is_positive(self):
        out = ind.macd(pd.Series(np.arange(1, 101, dtype=float)))
        self.assertGreater(out["macd"].iloc[-1], 0)

    def test_bollinger_known_values(self):
        out = ind.bollinger(pd.Series(np.arange(1, 21, dtype=float)), period=5, k=2)
        self.assertAlmostEqual(out["middle"].iloc[4], 3.0)
        self.assertAlmostEqual(out["upper"].iloc[4], 3 + 2 * 2 ** 0.5)
        self.assertAlmostEqual(out["percent_b"].iloc[4], 0.853553, places=5)

    def test_atr_constant_range(self):
        frame = make_frame([100.0] * 30)
        out = ind.atr(frame["high"], frame["low"], frame["close"], 3)
        self.assertAlmostEqual(out.iloc[-1], 2.0)


class EngineTests(TestCase):
    def test_rising_trend_summary(self):
        result = analyze_frame(make_frame(np.linspace(100, 200, 300)))
        self.assertEqual(result["signals"]["trend"], "bullish")
        self.assertEqual(result["signals"]["rsi_state"], "overbought")
        self.assertEqual(result["signals"]["macd_state"], "bullish")
        self.assertEqual(result["meta"]["warnings"], [])
        json.dumps(result)  # must be JSON-serialisable

    def test_short_series_reports_missing_indicators(self):
        result = analyze_frame(make_frame(np.linspace(100, 110, 10)))
        self.assertIsNone(result["indicators"]["sma_200"])
        self.assertIsNone(result["signals"]["trend"])
        self.assertTrue(result["meta"]["warnings"])

    def test_empty_frame_raises(self):
        with self.assertRaises(ValueError):
            analyze_frame(make_frame([]))


@override_settings(MARKET_DATA=MOCK_ONLY)
class AnalyzeApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            "tester", "tester@example.com", "a-long-test-password-1"
        )
        Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")

    def test_requires_login(self):
        response = self.client.get("/api/technical-analysis/analyze/?symbol=EURUSD")
        self.assertEqual(response.status_code, 403)

    def test_analyze_ok(self):
        self.client.force_login(self.user)
        response = self.client.get(
            "/api/technical-analysis/analyze/?symbol=EURUSD&timeframe=1h&limit=300"
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["meta"]["data_type"], "sample")
        self.assertEqual(body["meta"]["candles"], 300)
        self.assertTrue(0 <= body["indicators"]["rsi_14"] <= 100)

    def test_unknown_symbol(self):
        self.client.force_login(self.user)
        response = self.client.get("/api/technical-analysis/analyze/?symbol=NOPE")
        self.assertEqual(response.status_code, 404)

    def test_bad_timeframe(self):
        self.client.force_login(self.user)
        response = self.client.get("/api/technical-analysis/analyze/?symbol=EURUSD&timeframe=7m")
        self.assertEqual(response.status_code, 400)