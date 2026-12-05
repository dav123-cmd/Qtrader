import json

import numpy as np
import pandas as pd
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings

from market_data.models import Instrument

from .structure import (analyze_structure, detect_structure, equal_levels, find_fvgs,
                        find_swings, find_zones, support_resistance)
from .tests import MOCK_ONLY


def rows_frame(rows):
    index = pd.date_range("2026-01-01", periods=len(rows), freq="1h", tz="UTC")
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=index)
    df["volume"] = 100.0
    return df


def path_frame(closes, pad=0.5):
    rows, previous = [], closes[0]
    for c in closes:
        rows.append((previous, c + pad, c - pad, c))
        previous = c
    return rows_frame(rows)


ZIGZAG = [10, 12, 11, 13, 12, 14, 13, 11, 12, 10, 9]


class StructureTests(TestCase):
    def test_swing_points_are_confirmed_late(self):
        highs = [10, 11, 15, 12, 11, 12, 16, 13, 12, 11]
        df = rows_frame([(h - 1, h, h - 2, h - 1) for h in highs])
        swings = find_swings(df, strength=2)
        self.assertEqual([(s["type"], s["index"]) for s in swings],
                         [("high", 2), ("low", 4), ("high", 6)])
        self.assertTrue(all(s["confirmed_at"] == s["index"] + 2 for s in swings))
        self.assertTrue(all(s["confirmed_at"] <= len(df) - 1 for s in swings))

    def test_bos_and_choch_sequence(self):
        df = path_frame(ZIGZAG)
        trend, events = detect_structure(df, find_swings(df, strength=1))
        self.assertEqual([e["type"] for e in events], ["BOS", "BOS", "CHoCH", "BOS"])
        self.assertEqual([e["direction"] for e in events],
                         ["bullish", "bullish", "bearish", "bearish"])
        self.assertEqual(trend, "bearish")

    def test_swing_labels_and_trend(self):
        result = analyze_structure(path_frame(ZIGZAG), strength=1)
        self.assertEqual(result["swing_structure"], {"highs": "LH", "lows": "LL"})
        self.assertEqual(result["trend"], "bearish")
        self.assertEqual(result["last_event"]["type"], "BOS")

    def test_support_resistance_clusters(self):
        swings = [{"price": p, "time": f"t{i}"} for i, p in
                  enumerate([100.0, 100.2, 110.0, 120.0, 120.1, 119.9])]
        result = support_resistance(swings, price=105.0, tolerance=0.5)
        self.assertAlmostEqual(result["nearest_support"]["level"], 100.1)
        self.assertAlmostEqual(result["nearest_resistance"]["level"], 120.0)
        self.assertEqual(result["nearest_resistance"]["touches"], 3)
        self.assertEqual(len(result["levels"]), 2)  # the lone 110 swing is ignored

    def test_bullish_fvg_open_partial_filled(self):
        base = [(9, 10, 8, 9.5), (9.5, 14, 9, 13.5), (13.5, 15, 12, 14.5), (14.5, 16, 13, 15.5)]

        gaps = find_fvgs(rows_frame(base), min_size=1)
        self.assertEqual(len(gaps), 1)
        self.assertEqual((gaps[0]["direction"], gaps[0]["bottom"], gaps[0]["top"], gaps[0]["status"]),
                         ("bullish", 10.0, 12.0, "open"))

        partial = find_fvgs(rows_frame(base + [(15.5, 16, 11, 12)]), min_size=1)
        self.assertEqual(partial[0]["status"], "partially_filled")

        filled = find_fvgs(rows_frame(base + [(15.5, 16, 9.5, 10)]), min_size=1)
        self.assertEqual(filled, [])

    def test_bearish_fvg(self):
        rows = [(11, 12, 10, 10.5), (10.5, 11, 6, 6.5), (6.5, 8, 5, 7), (7, 7.5, 4, 5)]
        gaps = find_fvgs(rows_frame(rows), min_size=1)
        self.assertEqual(len(gaps), 1)
        self.assertEqual((gaps[0]["direction"], gaps[0]["bottom"], gaps[0]["top"]),
                         ("bearish", 8.0, 10.0))

    def test_zones_fresh_and_broken(self):
        df = path_frame(ZIGZAG)
        _, events = detect_structure(df, find_swings(df, strength=1))
        zones = find_zones(df, events)
        # The two demand zones were closed through, so only the two supply zones remain
        self.assertTrue(all(z["kind"] == "supply" and z["status"] == "fresh" for z in zones))
        self.assertEqual(sorted(z["bottom"] for z in zones), [11.5, 13.5])

    def test_equal_highs_swept_flag(self):
        def frame(final_high):
            rows = [(98.5, 99, 98, 98.5)] * 10
            rows[2] = (98.5, 100.0, 98, 98.5)
            rows[6] = (98.5, 100.1, 98, 98.5)
            rows[8] = (98.5, final_high, 98, 98.5)
            return rows_frame(rows)

        swings = [
            {"type": "high", "index": 2, "price": 100.0, "time": "a"},
            {"type": "high", "index": 6, "price": 100.1, "time": "b"},
        ]
        swept = equal_levels(frame(101.0), swings, tolerance=0.5)
        unswept = equal_levels(frame(99.0), swings, tolerance=0.5)
        self.assertEqual(swept[0]["type"], "equal_highs")
        self.assertTrue(swept[0]["swept"])
        self.assertFalse(unswept[0]["swept"])

    def test_output_is_json_serialisable(self):
        json.dumps(analyze_structure(path_frame(ZIGZAG), strength=1))

    def test_empty_frame_raises(self):
        with self.assertRaises(ValueError):
            analyze_structure(rows_frame([]))


@override_settings(MARKET_DATA=MOCK_ONLY)
class StructureApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            "tester", "tester@example.com", "a-long-test-password-1"
        )
        Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")

    def test_requires_login(self):
        response = self.client.get("/api/technical-analysis/structure/?symbol=EURUSD")
        self.assertEqual(response.status_code, 403)

    def test_structure_ok(self):
        self.client.force_login(self.user)
        response = self.client.get(
            "/api/technical-analysis/structure/?symbol=EURUSD&timeframe=1h&limit=300"
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        for key in ("trend", "swing_structure", "support_resistance",
                    "fair_value_gaps", "zones", "liquidity", "meta"):
            self.assertIn(key, body)
        self.assertEqual(body["meta"]["data_type"], "sample")

    def test_unknown_symbol(self):
        self.client.force_login(self.user)
        response = self.client.get("/api/technical-analysis/structure/?symbol=NOPE")
        self.assertEqual(response.status_code, 404)