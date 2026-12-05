import json
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from prediction_engine.dataset import DatasetConfig, default_path, load_dataset
from prediction_engine.evaluation import (MIN_AUC, MIN_FOLD_SHARE, MIN_T, MIN_TRADES, screen,
                                          walk_forward_evaluation)
from prediction_engine.model_zoo import DEFAULT_MODELS, make_models

MIN_ROWS = 2000


class Command(BaseCommand):
    help = "Walk-forward evaluation of baseline models on the trade-outcome dataset."

    def add_arguments(self, parser):
        parser.add_argument("--dataset", default=None)
        parser.add_argument("--models", default=",".join(DEFAULT_MODELS))
        parser.add_argument("--folds", type=int, default=5)
        parser.add_argument("--horizon", type=int, default=24)
        parser.add_argument("--cost-r", type=float, default=0.05,
                            help="Cost per trade in units of R (a rough spread allowance).")
        parser.add_argument("--seed", type=int, default=42)
        parser.add_argument("--report-dir", default=None)

    @staticmethod
    def _describe(stats):
        if not stats["trades"]:
            return "no trades"
        t = "n/a" if stats["t_stat"] is None else f"{stats['t_stat']:+.1f}"
        return f"{stats['trades']:,} trades, hit {stats['hit_rate']:.1%}, mean R {stats['mean_r']:+.3f} (t {t})"

    def _print(self, side, result, names, cost_r):
        pooled, write = result["pooled"], self.stdout.write
        write("")
        write(f"=== {side.upper()} setups | pooled out-of-sample, {len(result['folds'])} folds, "
              f"{pooled['rows']:,} test rows, base hit rate {pooled['base_rate']:.1%}, cost {cost_r} R/trade ===")
        write(f"always enter every setup: {self._describe(pooled['always_enter'])}")
        for name in names:
            stats = pooled["models"][name]
            auc = "n/a" if stats["auc"] is None else f"{stats['auc']:.3f}"
            skill = "n/a" if stats["brier_skill"] is None else f"{stats['brier_skill']:+.4f}"
            write(f"{name}: AUC {auc}, Brier skill {skill}")
            for key, t in stats["thresholds"].items():
                write(f"    p >= {key}: {self._describe(t)}")
            passing = screen(result, name)
            write("    SCREEN: " + (f"clears the bar at p >= {', '.join(passing)}" if passing
                                    else "no evidence of skill"))

    def handle(self, *args, **options):
        names = [n.strip() for n in options["models"].split(",") if n.strip()]
        try:
            make_models(names)
        except ValueError as exc:
            raise CommandError(str(exc))

        path = options["dataset"] or default_path(DatasetConfig(horizon=options["horizon"]))
        if not Path(path).exists():
            raise CommandError(f"Dataset not found: {path}. Run collect_history and build_dataset first.")
        df = load_dataset(path)
        if len(df) < MIN_ROWS:
            raise CommandError(f"Only {len(df)} rows. Collect more history first (collect_history), "
                               "then run build_dataset.")

        report = {"config": {
            "dataset": str(path), "models": names, "folds": options["folds"], "horizon": options["horizon"],
            "cost_r": options["cost_r"], "seed": options["seed"],
            "bar": {"min_auc": MIN_AUC, "min_trades": MIN_TRADES, "min_t": MIN_T, "min_fold_share": MIN_FOLD_SHARE},
            "created_at": datetime.now(timezone.utc).isoformat(),
        }}
        for side in ("long", "short"):
            result = walk_forward_evaluation(df, side, names, n_splits=options["folds"],
                                             horizon=options["horizon"], seed=options["seed"],
                                             cost_r=options["cost_r"])
            report[side] = result
            self._print(side, result, names, options["cost_r"])

        folder = Path(options["report_dir"] or Path(settings.BASE_DIR) / "data" / "reports")
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"baselines_{datetime.now(timezone.utc):%Y%m%d_%H%M%S}.json"
        target.write_text(json.dumps(report, indent=2, default=str))
        self.stdout.write(self.style.SUCCESS(f"\nReport saved to {target}"))