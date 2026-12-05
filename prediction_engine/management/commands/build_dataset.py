import json

from django.core.management.base import BaseCommand

from prediction_engine.dataset import (DatasetConfig, build_dataset, default_path,
                                       describe_dataset, save_dataset)


class Command(BaseCommand):
    help = "Build the pooled trade-outcome dataset from stored candles and print a sanity report."

    def add_arguments(self, parser):
        parser.add_argument("--timeframe", default="1h")
        parser.add_argument("--horizon", type=int, default=24)
        parser.add_argument("--stop-mult", type=float, default=1.5)
        parser.add_argument("--target-rr", type=float, default=2.0)
        parser.add_argument("--min-candles", type=int, default=400)
        parser.add_argument("--output", default=None)

    def handle(self, *args, **options):
        config = DatasetConfig(
            timeframe=options["timeframe"], horizon=options["horizon"], stop_mult=options["stop_mult"],
            target_rr=options["target_rr"], min_candles=options["min_candles"],
        )
        dataset, skipped = build_dataset(config)
        for symbol, reason in skipped:
            self.stdout.write(f"skipped {symbol}: {reason}")
        if dataset.empty:
            self.stderr.write("No dataset: run collect_history first.")
            return

        report = describe_dataset(dataset, config)
        self.stdout.write(json.dumps(report, indent=2))
        self.stdout.write(f"break-even hit rate for a {config.target_rr}R target: {report['break_even_hit_rate']}")

        path = options["output"] or default_path(config)
        save_dataset(dataset, path)
        self.stdout.write(self.style.SUCCESS(f"Saved {len(dataset)} rows to {path}"))