from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from backtesting.grids import GRIDS
from backtesting.jobs import run_backtest_job
from backtesting.models import BacktestRun


class Command(BaseCommand):
    help = "Run a backtest right now in this process."

    def add_arguments(self, parser):
        parser.add_argument("--strategy", required=True, choices=list(GRIDS))
        parser.add_argument("--kind", default="replay", choices=["replay", "walk_forward"])
        parser.add_argument("--variant", default="default")
        parser.add_argument("--profile", default="moderate")
        parser.add_argument("--equity", type=float, default=10000.0)
        parser.add_argument("--start", default=None)
        parser.add_argument("--end", default=None)
        parser.add_argument("--min-candles", type=int, default=600)
        parser.add_argument("--train-candles", type=int, default=2000)
        parser.add_argument("--test-candles", type=int, default=500)
        parser.add_argument("--cost-r", type=float, default=0.05)

    def handle(self, *args, **options):
        owner = get_user_model().objects.filter(is_superuser=True).order_by("id").first()
        run = BacktestRun.objects.create(user=owner, kind=options["kind"], strategy=options["strategy"], config={
            "strategy": options["strategy"], "variant": options["variant"], "profile": options["profile"],
            "start_equity": options["equity"], "start": options["start"], "end": options["end"],
            "min_candles": options["min_candles"], "train_candles": options["train_candles"],
            "test_candles": options["test_candles"], "cost_r": options["cost_r"]})
        run_backtest_job(run)
        run.refresh_from_db()
        self.stdout.write(f"Backtest #{run.id} {run.status}.")
        if run.error:
            self.stdout.write(self.style.ERROR(run.error))
        elif run.kind == "replay":
            m = run.results["metrics"]
            self.stdout.write(f"  {m['trades']} trades, return {m['total_return_pct']:+.2f}%, "
                              f"max drawdown {m['max_drawdown_pct']:.2f}%, final equity {m['final_equity']:,.2f}")
        else:
            oos = run.results["oos"]
            mean = "n/a" if oos["mean_r"] is None else f"{oos['mean_r']:+.3f}"
            self.stdout.write(f"  Verdict: {run.results['verdict'].upper()}. Out of sample: {oos['trades']} trades, "
                              f"net mean R {mean}.")
            for problem in run.results["problems"]:
                self.stdout.write(f"  - {problem}")