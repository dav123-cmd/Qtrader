from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from market_data.models import Instrument
from prediction_engine.history import load_stored_candles
from trading_strategies.models import StrategyVersion
from trading_strategies.service import evaluate_and_register
from trading_strategies.strategies import all_strategies


class Command(BaseCommand):
    help = "Evaluate every strategy variant on stored 1h candles: development screen, then one hold-out look."

    def add_arguments(self, parser):
        parser.add_argument("--timeframe", default="1h")
        parser.add_argument("--min-candles", type=int, default=600)
        parser.add_argument("--cost-r", type=float, default=0.05)
        parser.add_argument("--holdout", type=float, default=0.2)
        parser.add_argument("--only", default=None, help="Only this strategy key, for example breakout")

    def handle(self, *args, **options):
        frames, markets = {}, {}
        for instrument in Instrument.objects.filter(is_active=True):
            provider = settings.MARKET_DATA["PROVIDERS"].get(instrument.market)
            if provider in (None, "mock"):
                continue
            candles = load_stored_candles(instrument, options["timeframe"], provider)
            if len(candles) >= options["min_candles"]:
                frames[instrument.symbol], markets[instrument.symbol] = candles, instrument.market
        if not frames:
            raise CommandError("No instrument has enough stored real candles. Run collect_history first.")
        self.stdout.write(f"Evaluating on {len(frames)} instruments, "
                          f"net of {options['cost_r']} R per trade (hold-out {options['holdout']:.0%}).")

        for strategy in all_strategies():
            if options["only"] and strategy.spec.key != options["only"]:
                continue
            version = evaluate_and_register(strategy, frames, markets, options["cost_r"], options["holdout"])
            dev = version.metrics["dev"]
            self.stdout.write(f"\n{version.name} ({version.variant}): {version.status.upper()}")
            self.stdout.write(f"  {version.reason}")
            if dev["trades"]:
                t = "n/a" if dev["t_stat"] is None else f"{dev['t_stat']:+.1f}"
                self.stdout.write(f"  development: {dev['trades']:,} trades, hit rate {dev['hit_rate']:.1%} "
                                  f"(break-even {dev['break_even_hit_rate']:.1%}), net mean R {dev['mean_r']:+.3f} (t {t})")
            hold = version.metrics.get("holdout")
            if hold and hold["trades"]:
                self.stdout.write(f"  hold-out: {hold['trades']:,} trades, hit rate {hold['hit_rate']:.1%}, "
                                  f"net mean R {hold['mean_r']:+.3f}")

        total = StrategyVersion.objects.count()
        validated = StrategyVersion.objects.filter(status="validated").count()
        looks = StrategyVersion.objects.filter(holdout_trades__gt=0).count()
        self.stdout.write(f"\nStrategies tried so far: {total} ({validated} validated). Hold-out looks so far: {looks}.")
        if looks >= 3:
            self.stdout.write(self.style.WARNING(
                "The hold-out has been looked at several times. Confirm any lead on newer candles instead."))