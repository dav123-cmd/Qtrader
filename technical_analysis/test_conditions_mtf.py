import json

import numpy as np
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings

from market_data.models import Instrument

from .conditions import volatility_analysis, volume_analysis
from .engine import analyze_frame
from .multi_timeframe import combine_timeframes, summarize_timeframe
from .tests import MOCK_ONLY, make_frame


class VolumeTests(TestCase):
    def test_no_volume_is_unavailable(self):
        frame = make_frame(np.linspace(100, 110, 40))
        frame["volume"] = 0.0
        self.assertFalse(volume_analysis(frame)["available"])

    def test_volume_spike_state(self):
        frame = make_frame([100.0] * 30)
        frame.loc[frame.index[-1], "volume"] = 300.0
        result = volume_analysis(frame)
        self.assertAlmostEqual(result["relative_volume"], 3.0)
        self.assertEqual(result["state"], "high")

    def test_obv_confirms_rising_price(self):
        result = volume_analysis(make_frame(np.arange(1, 41)))
        self.assertEqual(result["obv_trend"], "rising")
        self.assertEqual(result["price_vs_obv"], "confirming")
        self.assertEqual(result["state"], "normal")

    def test_obv_bearish_divergence(self):
        closes, volumes = [100.0], [1.0]
        for i in range(40):  # small-volume rallies, heavy-volume drops
            if i % 2 == 0:
                closes.append(closes[-1] + 2)
                volumes.append(1.0)
            else:
                closes.append(closes[-1] - 1)
                volumes.append(5.0)
        frame = make_frame(closes)
        frame["volume"] = volumes
        self.assertEqual(volume_analysis(frame)["price_vs_obv"], "bearish_divergence")


class VolatilityTests(TestCase):
    def test_atr_regime_high_after_spike(self):
        frame = make_frame([100.0] * 120)
        frame.loc[frame.index[-1], ["high", "low"]] = [110.0, 90.0]
        result = volatility_analysis(frame)
        self.assertEqual(result["regime"], "high")
        self.assertAlmostEqual(result["atr_ratio"], 1.643, places=2)

    def test_bandwidth_squeeze(self):
        frame = make_frame([105.0, 95.0] * 50 + [100.0] * 30)
        result = volatility_analysis(frame)
        self.assertTrue(result["squeeze"])
        self.assertLessEqual(result["bandwidth_percentile"], 20)

    def test_short_series_returns_none(self):
        result = volatility_analysis(make_frame(np.linspace(100, 101, 10)))
        self.assertIsNone(result["regime"])
        self.assertIsNone(result["atr_pct"])

    def test_analyze_frame_includes_volume_and_volatility(self):
        result = analyze_frame(make_frame(np.linspace(100, 200, 300)))
        self.assertTrue(result["volume"]["available"])
        self.assertIn("regime", result["volatility"])
        json.dumps(result)


def fake(trend="bullish", macd="bullish", cloud="above", di="bullish", structure="bullish"):
    analysis = {
        "signals": {"trend": trend, "macd_state": macd, "ichimoku_cloud_position": cloud,
                    "di_direction": di, "adx_state": "trending", "rsi_state": "neutral"},
        "volatility": {"regime": "normal"},
    }
    return analysis, {"trend": structure, "last_event": None}


BEAR = dict(trend="bearish", macd="bearish", cloud="below", di="bearish", structure="bearish")


class MultiTimeframeTests(TestCase):
    def test_all_bullish_votes(self):
        summary = summarize_timeframe("1h", *fake())
        self.assertEqual(summary["bias"], "bullish")
        self.assertEqual(summary["score"], 1.0)
        self.assertEqual(summary["bullish_votes"], 5)

    def test_neutral_when_votes_cancel(self):
        summary = summarize_timeframe(
            "1h", *fake(trend="bullish", macd="bearish", cloud="inside", di="neutral", structure=None)
        )
        self.assertEqual(summary["score"], 0.0)
        self.assertEqual(summary["bias"], "neutral")

    def test_aligned_bullish_combination(self):
        summaries = [summarize_timeframe(tf, *fake()) for tf in ("15m", "1d", "1h", "4h")]
        combined = combine_timeframes(summaries)
        self.assertEqual([s["timeframe"] for s in combined["timeframes"]], ["1d", "4h", "1h", "15m"])
        overall = combined["overall"]
        self.assertEqual(overall["alignment"], "aligned_bullish")
        self.assertEqual(overall["bias"], "bullish")
        self.assertEqual(overall["conflicts"], [])
        self.assertEqual(overall["relationship"], "lower_confirms_higher")
        self.assertEqual(overall["agreement_ratio"], 1.0)

    def test_conflicting_timeframes(self):
        summaries = [
            summarize_timeframe("1d", *fake()), summarize_timeframe("4h", *fake()),
            summarize_timeframe("1h", *fake(**BEAR)), summarize_timeframe("15m", *fake(**BEAR)),
        ]
        overall = combine_timeframes(summaries)["overall"]
        self.assertEqual(overall["alignment"], "conflicted")
        self.assertEqual(len(overall["conflicts"]), 4)
        self.assertEqual(overall["relationship"], "lower_opposes_higher")
        self.assertEqual(overall["bias"], "neutral")  # weighted score is about 0.30

    def test_timeframe_without_evidence_is_ignored(self):
        empty = summarize_timeframe(
            "4h", *fake(trend=None, macd=None, cloud=None, di=None, structure=None)
        )
        self.assertIsNone(empty["bias"])
        combined = combine_timeframes([summarize_timeframe("1d", *fake()), empty])
        self.assertEqual(len(combined["timeframes"]), 2)
        self.assertEqual(combined["overall"]["alignment"], "aligned_bullish")
        self.assertIsNone(combined["overall"]["relationship"])


@override_settings(MARKET_DATA=MOCK_ONLY)
class MultiTimeframeApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            "tester", "tester@example.com", "a-long-test-password-1"
        )
        Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")

    def test_requires_login(self):
        response = self.client.get("/api/technical-analysis/multi-timeframe/?symbol=EURUSD")
        self.assertEqual(response.status_code, 403)

    def test_multi_timeframe_ok(self):
        self.client.force_login(self.user)
        response = self.client.get(
            "/api/technical-analysis/multi-timeframe/?symbol=EURUSD&timeframes=1d,4h,1h,15m"
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual([t["timeframe"] for t in body["timeframes"]], ["1d", "4h", "1h", "15m"])
        self.assertIn("alignment", body["overall"])

    def test_rejects_single_timeframe(self):
        self.client.force_login(self.user)
        response = self.client.get(
            "/api/technical-analysis/multi-timeframe/?symbol=EURUSD&timeframes=1h"
        )
        self.assertEqual(response.status_code, 400)

    def test_rejects_bad_timeframe(self):
        self.client.force_login(self.user)
        response = self.client.get(
            "/api/technical-analysis/multi-timeframe/?symbol=EURUSD&timeframes=1h,7m"
        )
        self.assertEqual(response.status_code, 400)

    def test_analyze_endpoint_now_includes_volume_and_volatility(self):
        self.client.force_login(self.user)
        body = self.client.get(
            "/api/technical-analysis/analyze/?symbol=EURUSD&timeframe=1h&limit=300"
        ).json()
        self.assertTrue(body["volume"]["available"])
        self.assertIn("atr_ratio", body["volatility"])