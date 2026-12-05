from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from prediction_engine.dataset import DatasetConfig, default_path, load_dataset
from prediction_engine.model_zoo import BUILDERS
from prediction_engine.models import ModelVersion
from prediction_engine.training import train_and_validate


class Command(BaseCommand):
    help = "Train a model, screen it on development data, then check the frozen hold-out once."

    def add_arguments(self, parser):
        parser.add_argument("--algorithm", required=True, choices=list(BUILDERS))
        parser.add_argument("--side", default="both", choices=["long", "short", "both"])
        parser.add_argument("--dataset", default=None)
        parser.add_argument("--folds", type=int, default=5)
        parser.add_argument("--horizon", type=int, default=24)
        parser.add_argument("--cost-r", type=float, default=0.05)
        parser.add_argument("--holdout", type=float, default=0.2)
        parser.add_argument("--seed", type=int, default=42)

    def handle(self, *args, **options):
        config = DatasetConfig(horizon=options["horizon"])
        path = options["dataset"] or default_path(config)
        if not Path(path).exists():
            raise CommandError(f"Dataset not found: {path}. Run collect_history and build_dataset first.")
        df = load_dataset(path)

        sides = ["long", "short"] if options["side"] == "both" else [options["side"]]
        for side in sides:
            version = train_and_validate(df, options["algorithm"], side, config, folds=options["folds"],
                                         cost_r=options["cost_r"], holdout_fraction=options["holdout"],
                                         seed=options["seed"])
            self.stdout.write(f"\n{version.algorithm} / {side}: {version.status.upper()}")
            self.stdout.write(f"  {version.reason}")
            holdout = version.metrics.get("holdout")
            if holdout and version.threshold is not None:
                s = holdout["thresholds"][f"{version.threshold:.2f}"]
                if s["trades"]:
                    self.stdout.write(f"  hold-out at p >= {version.threshold:.2f}: {s['trades']:,} trades, "
                                      f"hit {s['hit_rate']:.1%}, net mean R {s['mean_r']:+.3f}")

        total = ModelVersion.objects.count()
        looks = ModelVersion.objects.filter(holdout_rows__gt=0).count()
        validated = ModelVersion.objects.filter(status="validated").count()
        self.stdout.write(f"\nModels tried so far: {total} ({validated} validated). "
                          f"Hold-out looks so far: {looks}.")
        if looks >= 3:
            self.stdout.write(self.style.WARNING(
                "The hold-out has been looked at several times and is no longer a clean test. "
                "Rely on monitor_models with newer candles to confirm any model."))