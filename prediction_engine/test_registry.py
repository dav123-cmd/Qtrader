import shutil
import tempfile
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from central_intelligence.decision import decide
from central_intelligence.report import build_report
from central_intelligence.test_decision_helpers import NOW, make_evidence
from market_data.models import Instrument
from market_data.types import CandleData

from .dataset import DatasetConfig, save_dataset
from .features import FEATURE_COLUMNS
from .inference import estimate_for_instrument
from .models import ModelCheck, ModelVersion
from .monitoring import check_model
from .registry import ArtifactError, load_model, split_holdout
from .test_models import synthetic_dataset
from .tests import synthetic_ohlcv
from .training import train_and_validate

CONFIG = DatasetConfig(horizon=1)  # the synthetic labels are independent between rows
TRAIN = dict(config=CONFIG, folds=4, feature_columns=["f0", "f1"])


class TempModelDirMixin:
    def setUp(self):
        super().setUp()
        self.model_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.model_dir, True)

    def train(self, df, **overrides):
        with self.settings(MODEL_DIR=self.model_dir):
            return train_and_validate(df, "logistic", "long", **{**TRAIN, **overrides})


class HoldoutAndTrainingTests(TempModelDirMixin, TestCase):
    def test_holdout_split_is_chronological_and_purged(self):
        df = synthetic_dataset()
        development, holdout, start = split_holdout(df, 0.2)
        self.assertLess(development.index.max(), start)
        self.assertLess(development["label_end"].max(), start)
        self.assertGreaterEqual(holdout.index.min(), start)
        self.assertAlmostEqual(len(holdout) / len(df), 0.2, delta=0.01)

    def test_a_real_signal_is_validated_and_saved(self):
        version = self.train(synthetic_dataset(signal=True))
        self.assertEqual(version.status, "validated", version.reason)
        self.assertIsNotNone(version.threshold)
        self.assertGreater(version.holdout_rows, 0)
        self.assertIn("holdout", version.metrics)
        self.assertTrue(Path(version.artifact_path).exists())
        model = load_model(version)  # the checksum matches
        self.assertEqual(model.predict_proba(np.zeros((2, 2))).shape, (2, 2))
        self.assertEqual(ModelVersion.objects.count(), 1)

    def test_noise_is_rejected_and_the_holdout_stays_untouched(self):
        version = self.train(synthetic_dataset(signal=False, seed=1))
        self.assertEqual(version.status, "rejected")
        self.assertIn("development", version.reason)
        self.assertEqual(version.holdout_rows, 0)
        self.assertNotIn("holdout", version.metrics)
        self.assertEqual(version.artifact_path, "")

    def test_a_signal_that_vanishes_in_the_holdout_is_rejected(self):
        df = synthetic_dataset(signal=True)
        times = df.index.unique().sort_values()
        broken = df.index >= times[int(len(times) * 0.8)]
        y = (np.random.default_rng(3).random(int(broken.sum())) < 0.27).astype(float)
        df.loc[broken, "y_long"] = y
        df.loc[broken, "r_long"] = np.where(y == 1, 2.0, -1.0)

        version = self.train(df)
        self.assertEqual(version.status, "rejected")
        self.assertIn("hold-out", version.reason)
        self.assertGreater(version.holdout_rows, 0)
        self.assertEqual(version.artifact_path, "")

    def test_a_tampered_model_file_is_refused(self):
        version = self.train(synthetic_dataset(signal=True))
        with open(version.artifact_path, "ab") as handle:
            handle.write(b"x")
        with self.assertRaisesMessage(ArtifactError, "checksum"):
            load_model(version)


class FakeService:
    def __init__(self, data_type="historical"):
        self.data_type = data_type

    def get_candles(self, instrument, timeframe, limit=300, use_cache=True):
        frame = synthetic_ohlcv(320)
        candles = [CandleData(ts.to_pydatetime(), r.open, r.high, r.low, r.close, r.volume)
                   for ts, r in frame.iterrows()]
        return SimpleNamespace(candles=candles, data_type=self.data_type)


def make_version(side, status="validated", instruments=("EURUSD",)):
    return ModelVersion.objects.create(
        algorithm="logistic", side=side, status=status, timeframe="1h", threshold=0.35, base_rate=0.25,
        feature_columns=FEATURE_COLUMNS, instruments=list(instruments), artifact_path="x", artifact_sha256="y",
        trained_through="2026-01-01T00:00:00Z")


class InferenceTests(TestCase):
    STUB = SimpleNamespace(predict_proba=lambda X: np.tile([0.6, 0.4], (len(X), 1)))

    def estimate(self, symbol="EURUSD", timeframe="1h", data_type="historical"):
        instrument = Instrument.objects.get_or_create(symbol=symbol, defaults={"name": symbol, "market": "forex"})[0]
        with patch("prediction_engine.inference.load_model", return_value=self.STUB), \
                patch("prediction_engine.inference.MarketDataService", return_value=FakeService(data_type)):
            return estimate_for_instrument(instrument, timeframe)

    def test_only_validated_matching_models_are_used(self):
        make_version("long")
        make_version("short", status="retired")
        result = self.estimate()
        self.assertEqual(list(result), ["long"])
        self.assertAlmostEqual(result["long"]["probability"], 0.4)
        self.assertEqual(result["long"]["threshold"], 0.35)

        make_version("short")
        self.assertEqual(set(self.estimate()), {"long", "short"})

    def test_not_applicable_cases_return_none(self):
        self.assertIsNone(self.estimate())  # no models at all
        make_version("long")
        self.assertIsNone(self.estimate(timeframe="4h"))          # trained on 1h only
        self.assertIsNone(self.estimate(symbol="GBPUSD"))         # not in the training set
        self.assertIsNone(self.estimate(data_type="sample"))      # never from sample data


def estimate(p, base=0.25, threshold=0.35):
    return {"probability": p, "threshold": threshold, "base_rate": base, "model_id": 3, "algorithm": "lightgbm"}


class DecisionIntegrationTests(SimpleTestCase):
    def test_model_estimate_is_one_weighted_check(self):
        evidence = make_evidence()
        evidence["model_estimate"] = {"long": estimate(0.50)}
        result = decide(evidence, now=NOW)
        check = next(c for c in result["checklist"] if c["name"] == "model_estimate")
        self.assertEqual((check["result"], check["weight"]), ("pass", 1.5))
        self.assertIn("validated model #3", check["note"])

        evidence["model_estimate"] = {"long": estimate(0.20)}
        weak = decide(evidence, now=NOW)
        self.assertEqual(next(c for c in weak["checklist"] if c["name"] == "model_estimate")["result"], "fail")
        self.assertLess(weak["evidence"]["score"], result["evidence"]["score"])

    def test_missing_estimate_is_reported_as_not_assessed(self):
        result = decide(make_evidence(), now=NOW)
        self.assertNotIn("model_estimate", [c["name"] for c in result["checklist"]])
        self.assertTrue(any("machine-learning estimate" in n for n in result["not_assessed"]))

        bearish = make_evidence("bearish")
        bearish["model_estimate"] = {"long": estimate(0.60)}  # the wrong side is ignored
        self.assertNotIn("model_estimate", [c["name"] for c in decide(bearish, now=NOW)["checklist"]])

    def test_a_model_cannot_override_a_hard_gate(self):
        evidence = make_evidence()
        evidence["analysis"]["meta"]["data_type"] = "sample"
        evidence["model_estimate"] = {"long": estimate(0.90)}
        self.assertEqual(decide(evidence, now=NOW)["action"], "NO TRADE")

    def test_report_shows_the_model_estimate(self):
        for p, stance in ((0.50, "supports"), (0.20, "caution")):
            evidence = make_evidence()
            evidence["model_estimate"] = {"long": estimate(p)}
            decision = decide(evidence, now=NOW)
            report = build_report(decision, evidence)
            section = next(s for s in report["sections"] if s["key"] == "model")
            self.assertEqual(section["items"][0]["stance"], stance)
            self.assertIn("chance of the target before the stop", section["items"][0]["value"])


class MonitoringTests(TempModelDirMixin, TestCase):
    def trained(self):
        df = synthetic_dataset(signal=True)
        version = self.train(df)
        self.assertEqual(version.status, "validated", version.reason)
        return df, version

    @staticmethod
    def combined(df, future):
        return pd.concat([df, future]).sort_index(kind="stable")

    def test_a_model_that_stops_working_is_retired(self):
        df, version = self.trained()
        future = synthetic_dataset(signal=False, n_times=800, seed=5, start="2026-07-01")
        check = check_model(version, self.combined(df, future))
        version.refresh_from_db()
        self.assertTrue(check.degraded)
        self.assertEqual(version.status, "retired")
        self.assertIn("Degraded", version.reason)

    def test_a_model_that_keeps_working_stays_validated(self):
        df, version = self.trained()
        future = synthetic_dataset(signal=True, n_times=800, seed=6, start="2026-07-01")
        check = check_model(version, self.combined(df, future))
        version.refresh_from_db()
        self.assertFalse(check.degraded)
        self.assertEqual(version.status, "validated")
        self.assertGreater(check.auc, 0.7)

    def test_too_little_new_data_changes_nothing(self):
        df, version = self.trained()
        future = synthetic_dataset(signal=False, n_times=100, seed=7, start="2026-07-01")  # 200 rows
        check = check_model(version, self.combined(df, future))
        version.refresh_from_db()
        self.assertEqual((check.rows, check.degraded, version.status), (200, False, "validated"))
        self.assertIn("need 500", check.detail)

    def test_an_unverifiable_model_is_retired(self):
        df, version = self.trained()
        with open(version.artifact_path, "ab") as handle:
            handle.write(b"x")
        future = synthetic_dataset(signal=True, n_times=800, seed=6, start="2026-07-01")
        check = check_model(version, self.combined(df, future))
        version.refresh_from_db()
        self.assertTrue(check.degraded)
        self.assertEqual(version.status, "retired")
        self.assertEqual(ModelCheck.objects.filter(model_version=version).count(), 1)


class CommandTests(TempModelDirMixin, TestCase):
    def test_train_model_command(self):
        df = synthetic_dataset(signal=True, n_times=3000, columns=tuple(FEATURE_COLUMNS))
        path = Path(self.model_dir) / "ds.csv.gz"
        save_dataset(df, path)
        out = StringIO()
        with self.settings(MODEL_DIR=self.model_dir):
            call_command("train_model", algorithm="logistic", side="long", dataset=str(path),
                         horizon=1, folds=4, stdout=out)
        text = out.getvalue()
        self.assertIn("VALIDATED", text)
        self.assertIn("Models tried so far: 1", text)
        self.assertEqual(ModelVersion.objects.get().status, "validated")

    def test_monitor_models_with_nothing_to_monitor(self):
        out = StringIO()
        call_command("monitor_models", stdout=out)
        self.assertIn("No validated models", out.getvalue())