import time

from django.conf import settings
from django.core.management.base import BaseCommand

from market_data.models import Candle, Instrument
from market_data.providers.base import ProviderError
from market_data.services import MarketDataService


class Command(BaseCommand):
    help = "Fetch the history each provider offers and store it. Run it regularly so the dataset keeps growing."

    def add_arguments(self, parser):
        parser.add_argument("--markets", default="forex,stocks,commodities,indices,crypto")
        parser.add_argument("--timeframe", default="1h")
        parser.add_argument("--limit", type=int, default=20000)
        parser.add_argument("--sleep", type=float, default=1.0, help="Pause between instruments, in seconds.")

    def handle(self, *args, **options):
        markets = [m.strip() for m in options["markets"].split(",") if m.strip()]
        timeframe = options["timeframe"]
        service = MarketDataService()

        for instrument in Instrument.objects.filter(is_active=True, market__in=markets):
            provider = settings.MARKET_DATA["PROVIDERS"].get(instrument.market)
            if provider in (None, "mock"):
                self.stdout.write(f"{instrument.symbol}: skipped (provider is {provider})")
                continue
            try:
                result = service.get_candles(instrument, timeframe, limit=options["limit"], use_cache=False)
            except ProviderError as exc:
                self.stderr.write(f"{instrument.symbol}: failed ({exc})")
                continue
            stored = Candle.objects.filter(instrument=instrument, timeframe=timeframe, source=provider).count()
            self.stdout.write(f"{instrument.symbol}: fetched {len(result.candles)}, {stored} stored in total")
            time.sleep(options["sleep"])