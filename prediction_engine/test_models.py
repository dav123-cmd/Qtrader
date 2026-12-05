import json
import tempfile
import unittest
from io import StringIO
from pathlib import Path

import numpy as np
import pandas as pd
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from .dataset import save_dataset
from .evaluation import evaluate_predictions, screen, trade_stats, walk_forward_evaluation
from .features import FEATURE_COLUMNS
from .model_zoo import make_models

try:
    import lightgbm  # noqa: F401
    import xgboost  # noqa: F401
    HAS_BOOSTED = True
except ImportError:
    HAS_BOOSTED = False


def synthetic_dataset(signal=True, n_times=3000, seed=0, columns=("f0", "f1"),start="2026-01-01"):
    """Two pooled instruments. With signal=True, the first feature predicts long outcomes."""
    rng = np.random.default_rng(seed)
    index = pd.date_range(start, periods=n_times, freq="1h", tz="UTC")
    frames = []
    for name in ("A", "B"):
        data = {c: rng.normal(size=n_times) for c in columns}
        first = data[columns[0]]
        for side in ("long", "short"):
            logit = (2.0 * first - 1.2) if (signal and side == "long") else np.full(n_times, -1.0)
            y = (rng.random(n_times) < 1 / (1 + np.exp(-logit))).astype(float)
            data[f"y_{side}"] = y
            data[f"r_{side}"] = np.where(y == 1, 2.0, -1.0)
            data[f"outcome_{side}"] = np.where(y == 1, 1.0, -1.0)
        frame = pd.DataFrame(data, index=index)
        frame["instrument"], frame["market"] = name, "forex"
        frame["label_end"] = index + pd.Timedelta(hours=24)
        frames.append(frame)
    return pd.concat(frames).sort_index(kind="stable")


class EvaluationTests(SimpleTestCase):
    def test_trade_stats(self):
        stats = trade_stats([2, -1, -1, 2], [1, 0, 0, 1], horizon=2)
        self.assertEqual((stats["trades"], stats["hit_rate"], stats["total_r"]), (4, 0.5, 2.0))
        self.assertAlmostEqual(stats["mean_r"], 0.5)
        self.assertAlmostEqual(stats["se_r"], 1.2247449, places=6)  # std 1.732 / sqrt(4 / 2)
        self.assertAlmostEqual(stats["t_stat"], 0.4082483, places=6)

    def test_trade_stats_with_no_trades(self):
        stats = trade_stats([], [], horizon=24)
        self.assertEqual((stats["trades"], stats["hit_rate"], stats["mean_r"]), (0, None, None))

    def test_perfect_predictor(self):
        y = np.array([1, 0, 1, 0, 0, 1, 0, 1], dtype=float)
        r = np.where(y == 1, 2.0, -1.0)
        out = evaluate_predictions(y, y, r, base_rate=y.mean(), horizon=1, thresholds=(0.5,))
        self.assertEqual(out["auc"], 1.0)
        self.assertAlmostEqual(out["brier_skill"], 1.0, places=5)
        stats = out["thresholds"]["0.50"]
        self.assertEqual((stats["trades"], stats["hit_rate"], stats["mean_r"]), (4, 1.0, 2.0))

    def test_constant_predictor_has_no_skill(self):
        rng = np.random.default_rng(0)
        y = (rng.random(500) < 0.3).astype(float)
        r = np.where(y == 1, 2.0, -1.0)
        out = evaluate_predictions(y, np.full(500, 0.3), r, base_rate=0.3, horizon=1)
        self.assertAlmostEqual(out["auc"], 0.5)
        self.assertAlmostEqual(out["brier_skill"], 0.0)

    def test_cost_is_deducted_from_every_trade(self):
        y = np.array([1, 0, 1, 0], dtype=float)
        r = np.where(y == 1, 2.0, -1.0)
        out = evaluate_predictions(y, y, r, base_rate=0.5, horizon=1, thresholds=(0.5,), cost_r=0.1)
        self.assertAlmostEqual(out["thresholds"]["0.50"]["mean_r"], 1.9)


class ModelZooTests(SimpleTestCase):
    def test_factory_names_and_unknown(self):
        factories = make_models(["logistic", "forest"])
        self.assertEqual(list(factories), ["logistic", "forest"])
        self.assertTrue(hasattr(factories["logistic"](), "fit"))
        with self.assertRaises(ValueError):
            make_models(["nope"])

    @unittest.skipUnless(HAS_BOOSTED, "xgboost and lightgbm are not installed")
    def test_boosted_trees_train_and_predict(self):
        rng = np.random.default_rng(0)
        X = rng.normal(size=(600, 4))
        y = (X[:, 0] > 0).astype(int)
        for name in ("xgboost", "lightgbm"):
            model = make_models([name])[name]()
            model.fit(X, y)
            p = model.predict_proba(X)[:, 1]
            self.assertEqual(p.shape, (600,))
            self.assertGreater(p[y == 1].mean(), p[y == 0].mean() + 0.1, name)


class WalkForwardTests(SimpleTestCase):
    KWARGS = dict(feature_columns=["f0", "f1"], n_splits=3, horizon=1)  # labels are independent here

    def test_planted_signal_is_found(self):
        result = walk_forward_evaluation(synthetic_dataset(signal=True), "long", ["logistic", "forest"],
                                         thresholds=(0.40, 0.50), **self.KWARGS)
        for name in ("logistic", "forest"):
            pooled = result["pooled"]["models"][name]
            self.assertGreater(pooled["auc"], 0.70, name)
            self.assertGreater(pooled["thresholds"]["0.50"]["mean_r"], 0.3, name)
            self.assertTrue(screen(result, name), name)

    def test_pure_noise_has_no_skill(self):
        result = walk_forward_evaluation(synthetic_dataset(signal=False, seed=1), "long",
                                         ["logistic", "forest"], **self.KWARGS)
        for name in ("logistic", "forest"):
            pooled = result["pooled"]["models"][name]
            self.assertTrue(0.44 < pooled["auc"] < 0.56, name)
            self.assertLess(pooled["brier_skill"], 0.01, name)
            self.assertEqual(screen(result, name), [], name)

    def test_runs_are_deterministic(self):
        df = synthetic_dataset(signal=True)
        first = walk_forward_evaluation(df, "long", ["forest"], seed=7, **self.KWARGS)
        second = walk_forward_evaluation(df, "long", ["forest"], seed=7, **self.KWARGS)
        self.assertEqual(first["pooled"]["models"]["forest"]["auc"], second["pooled"]["models"]["forest"]["auc"])

    def test_folds_move_forward_and_purge_overlaps(self):
        result = walk_forward_evaluation(synthetic_dataset(), "long", ["logistic"], **self.KWARGS)
        starts = [f["test_start"] for f in result["folds"]]
        self.assertEqual(starts, sorted(starts))
        self.assertEqual(len(set(starts)), 3)
        for fold in result["folds"]:
            self.assertGreater(fold["purged"], 0)
            self.assertGreater(fold["train_rows"], 0)
            self.assertGreater(fold["test_rows"], 0)
        self.assertEqual(sum(f["test_rows"] for f in result["folds"]), result["pooled"]["rows"])


class EvaluateCommandTests(SimpleTestCase):
    def run_command(self, df, **options):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ds.csv.gz"
            save_dataset(df, path)
            out = StringIO()
            call_command("evaluate_baselines", dataset=str(path), report_dir=folder, stdout=out, **options)
            reports = list(Path(folder).glob("baselines_*.json"))
            report = json.loads(reports[0].read_text()) if reports else None
        return out.getvalue(), report

    def test_command_prints_and_saves_a_report(self):
        df = synthetic_dataset(signal=True, n_times=1500, columns=tuple(FEATURE_COLUMNS))
        output, report = self.run_command(df, models="logistic,forest", folds=3, horizon=1, cost_r=0.0)
        for expected in ("always enter", "logistic", "forest", "SCREEN"):
            self.assertIn(expected, output)
        self.assertEqual(set(report) >= {"config", "long", "short"}, True)
        self.assertEqual(report["config"]["models"], ["logistic", "forest"])
        self.assertEqual(len(report["long"]["folds"]), 3)

    def test_too_little_data_is_refused(self):
        df = synthetic_dataset(n_times=250, columns=tuple(FEATURE_COLUMNS))  # 500 rows
        with self.assertRaisesMessage(CommandError, "Only 500 rows"):
            self.run_command(df, models="logistic")