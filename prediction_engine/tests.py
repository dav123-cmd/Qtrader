from django.test import TestCase

# Create your tests here.
import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings

from market_data.models import Candle, Instrument
from market_data.providers.base import ProviderError

from .dataset import (DatasetConfig, build_dataset, build_instrument_frame, describe_dataset, load_dataset)
from .features import FEATURE_COLUMNS, build_features
from .history import load_stored_candles
from .labels import label_frame, triple_barrier
from .splits import walk_forward_splits


def synthetic_ohlcv(n=600, seed=0, sigma=0.002):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, sigma, n)))
    prev = np.concatenate([[100.0], close[:-1]])
    high = np.maximum(prev, close) * (1 + np.abs(rng.normal(0, sigma / 3, n)))
    low = np.minimum(prev, close) * (1 - np.abs(rng.normal(0, sigma / 3, n)))
    index = pd.date_range("2026-01-01", periods=n, freq="1h", tz="UTC")
    return pd.DataFrame({"open": prev, "high": high, "low": low, "close": close, "volume": 100.0}, index=index)


def store_candles(instrument, frame, source="yahoo", data_type="historical"):
    Candle.objects.bulk_create([
        Candle(instrument=instrument, timeframe="1h", timestamp=ts.to_pydatetime(),
               open=Decimal(str(round(r.open, 8))), high=Decimal(str(round(r.high, 8))),
               low=Decimal(str(round(r.low, 8))), close=Decimal(str(round(r.close, 8))),
               volume=Decimal("100"), source=source, data_type=data_type)
        for ts, r in frame.iterrows()
    ])


YAHOO = {"PROVIDERS": {"forex": "yahoo", "stocks": "yahoo", "crypto": "mock", "commodities": "yahoo",
                       "indices": "yahoo"}, "CACHE_SECONDS": {"1h": 60}}


class LabelTests(SimpleTestCase):
    def test_long_outcomes_and_unlabelled_tail(self):
        close = np.array([100.0, 100.5, 101.0, 102.0, 101.0, 100.0])
        high = np.array([100.5, 101.0, 103.2, 102.5, 101.5, 100.5])
        low = np.array([99.5, 99.6, 100.5, 101.0, 100.5, 99.5])
        outcome, r = triple_barrier(high, low, close, np.ones(6), side=1, horizon=3)
        self.assertEqual((outcome[0], r[0]), (1.0, 2.0))                 # target hit on the second candle
        self.assertEqual(outcome[1], 0.0)                                # timeout
        self.assertAlmostEqual(r[1], (101.0 - 100.5) / 1.5)              # partial result at the horizon
        self.assertEqual((outcome[2], r[2]), (-1.0, -1.0))               # low equals the stop: stop hit
        self.assertTrue(np.isnan(outcome[3:]).all())                     # not enough future candles

    def test_same_candle_counts_as_a_stop(self):
        close = np.array([100.0, 100.0, 100.0, 100.0])
        high = np.array([100.0, 104.0, 100.0, 100.0])
        low = np.array([100.0, 98.0, 100.0, 100.0])
        outcome, _ = triple_barrier(high, low, close, np.ones(4), side=1, horizon=2)
        self.assertEqual(outcome[0], -1.0)

    def test_short_is_the_mirror_image(self):
        close = np.array([100.0, 99.0, 98.0, 97.0])
        high = np.array([100.0, 100.5, 99.0, 98.0])
        low = np.array([100.0, 98.5, 96.8, 96.0])
        outcome, r = triple_barrier(high, low, close, np.ones(4), side=-1, horizon=2)
        self.assertEqual((outcome[0], r[0]), (1.0, 2.0))

    def test_random_walk_is_near_the_theoretical_ratio(self):
        df = synthetic_ohlcv(n=15000, seed=7)
        atr = pd.Series(np.nan, index=df.index)
        from technical_analysis import indicators as ind
        atr = ind.atr(df["high"], df["low"], df["close"], 14)
        labels = label_frame(df, atr, stop_mult=1.5, target_rr=2.0, horizon=96)
        for side in ("long", "short"):
            outcome = labels[f"outcome_{side}"].dropna()
            targets, stops = (outcome == 1).sum(), (outcome == -1).sum()
            self.assertTrue(0.15 < targets / (targets + stops) < 0.50, side)  # about 1/3 without drift
            self.assertLess(abs(labels[f"r_{side}"].mean()), 0.4, side)


class FeatureTests(SimpleTestCase):
    def test_features_never_use_future_data(self):
        df = synthetic_ohlcv(600)
        full = build_features(df)
        partial = build_features(df.iloc[:450])
        pd.testing.assert_frame_equal(full.iloc[:450], partial, check_exact=False,
                                      rtol=1e-9, atol=1e-12, check_freq=False)

    def test_features_are_complete_after_warmup(self):
        features = build_features(synthetic_ohlcv(700)).iloc[250:]
        self.assertEqual(list(features.columns), FEATURE_COLUMNS)
        self.assertTrue(np.isfinite(features.to_numpy()).all())

    def test_features_do_not_depend_on_price_scale(self):
        df = synthetic_ohlcv(500)
        scaled = df.copy()
        for column in ("open", "high", "low", "close"):
            scaled[column] *= 10
        pd.testing.assert_frame_equal(build_features(df), build_features(scaled), check_exact=False,
                                      rtol=1e-6, atol=1e-9, check_freq=False)

    def test_time_features_are_cyclic(self):
        features = build_features(synthetic_ohlcv(300))
        for column in ("hour_sin", "hour_cos", "dow_sin", "dow_cos"):
            self.assertTrue(features[column].abs().le(1).all())
        self.assertEqual(features["hour_cos"].iloc[0], 1.0)  # the first candle is at 00:00 UTC


class DatasetTests(TestCase):
    def test_instrument_frame_has_labels_and_label_end(self):
        frame = build_instrument_frame(synthetic_ohlcv(700), "EURUSD", "forex", DatasetConfig(horizon=24))
        self.assertTrue(300 < len(frame) <= 477)
        self.assertTrue(frame["y_long"].isin([0.0, 1.0]).all())
        self.assertTrue(frame["y_short"].isin([0.0, 1.0]).all())
        self.assertTrue(((frame["label_end"] - frame.index) == pd.Timedelta(hours=24)).all())
        self.assertEqual(set(frame["instrument"]), {"EURUSD"})

    def test_loader_ignores_sample_data_and_sorts(self):
        eur = Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")
        frame = synthetic_ohlcv(5)
        store_candles(eur, frame.iloc[[3, 0, 2]], source="yahoo")
        store_candles(eur, frame.iloc[[1, 4]], source="mock", data_type="sample")
        loaded = load_stored_candles(eur, "1h", "yahoo")
        self.assertEqual(len(loaded), 3)
        self.assertTrue(loaded.index.is_monotonic_increasing)
        self.assertEqual(str(loaded.index.tz), "UTC")
        self.assertEqual(loaded["close"].dtype, float)

    @override_settings(MARKET_DATA=YAHOO)
    def test_build_dataset_pools_instruments_and_skips_short_history(self):
        eur = Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")
        gbp = Instrument.objects.create(symbol="GBPUSD", name="British Pound / US Dollar", market="forex")
        aapl = Instrument.objects.create(symbol="AAPL", name="Apple", market="stocks")
        Instrument.objects.create(symbol="BTCUSD", name="Bitcoin", market="crypto")
        store_candles(eur, synthetic_ohlcv(700, seed=1))
        store_candles(gbp, synthetic_ohlcv(700, seed=2))
        store_candles(aapl, synthetic_ohlcv(50, seed=3))

        dataset, skipped = build_dataset(DatasetConfig(min_candles=400))
        self.assertEqual(set(dataset["instrument"]), {"EURUSD", "GBPUSD"})
        self.assertTrue(dataset.index.is_monotonic_increasing)
        self.assertEqual({symbol for symbol, _ in skipped}, {"AAPL", "BTCUSD"})

    def test_describe_dataset(self):
        df = pd.DataFrame({
            "instrument": ["A"] * 4,
            "outcome_long": [1.0, -1.0, -1.0, 0.0], "r_long": [2.0, -1.0, -1.0, 0.3],
            "outcome_short": [-1.0, 1.0, 0.0, -1.0], "r_short": [-1.0, 2.0, 0.1, -1.0],
        }, index=pd.date_range("2026-01-01", periods=4, freq="1h", tz="UTC"))
        stats = describe_dataset(df, DatasetConfig())
        self.assertEqual(stats["sides"]["long"], {"target_rate": 0.25, "stop_rate": 0.5,
                                                  "timeout_rate": 0.25, "mean_r": 0.075})
        self.assertAlmostEqual(stats["break_even_hit_rate"], 0.3333, places=4)


class SplitTests(SimpleTestCase):
    @staticmethod
    def pooled():
        config = DatasetConfig(horizon=24)
        frames = [build_instrument_frame(synthetic_ohlcv(900, seed=s), name, "forex", config)
                  for s, name in ((1, "EURUSD"), (2, "GBPUSD"))]
        return pd.concat(frames).sort_index(kind="stable")

    def test_train_labels_end_before_test_starts(self):
        df = self.pooled()
        splits = list(walk_forward_splits(df, n_splits=4))
        self.assertEqual(len(splits), 4)
        for split in splits:
            self.assertGreater(len(split.train), 0)
            self.assertGreater(len(split.test), 0)
            self.assertLess(df.index[split.train].max(), split.test_start)
            self.assertLess(df["label_end"].iloc[split.train].max(), split.test_start)
            self.assertEqual(df.index[split.test].min(), split.test_start)

    def test_test_blocks_are_consecutive_and_disjoint(self):
        df = self.pooled()
        times = df.index.unique().sort_values()
        splits = list(walk_forward_splits(df, n_splits=4))
        for earlier, later in zip(splits, splits[1:]):
            self.assertEqual(times[times.get_loc(earlier.test_end) + 1], later.test_start)
            self.assertFalse(set(earlier.test) & set(later.test))

    def test_purging_removes_exactly_the_overlapping_rows(self):
        df = self.pooled()
        for split in walk_forward_splits(df, n_splits=4):
            overlapping = ((df.index < split.test_start)
                           & (df.index >= split.test_start - pd.Timedelta(hours=24))).sum()
            self.assertGreater(split.purged, 0)
            self.assertEqual(split.purged, overlapping)


class CommandTests(TestCase):
    @override_settings(MARKET_DATA=YAHOO)
    def test_collect_history_skips_mock_and_survives_errors(self):
        Instrument.objects.create(symbol="BTCUSD", name="Bitcoin", market="crypto")
        Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")
        Instrument.objects.create(symbol="GBPUSD", name="British Pound / US Dollar", market="forex")
        out, err = StringIO(), StringIO()
        with patch("prediction_engine.management.commands.collect_history.MarketDataService") as service:
            service.return_value.get_candles.side_effect = [SimpleNamespace(candles=[1, 2, 3]),
                                                            ProviderError("boom")]
            call_command("collect_history", sleep=0, stdout=out, stderr=err)
        self.assertEqual(service.return_value.get_candles.call_count, 2)
        self.assertIn("BTCUSD: skipped", out.getvalue())
        self.assertIn("EURUSD: fetched 3", out.getvalue())
        self.assertIn("boom", err.getvalue())

    @override_settings(MARKET_DATA=YAHOO)
    def test_build_dataset_command_writes_a_loadable_file(self):
        eur = Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")
        store_candles(eur, synthetic_ohlcv(700))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ds.csv.gz"
            out = StringIO()
            call_command("build_dataset", output=str(path), min_candles=300, stdout=out)
            self.assertTrue(path.exists())
            loaded = load_dataset(path)
        self.assertGreater(len(loaded), 100)
        self.assertTrue(set(FEATURE_COLUMNS) <= set(loaded.columns))
        self.assertIn("break-even hit rate", out.getvalue())