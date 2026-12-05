from django.core.management.base import BaseCommand
from market_data.models import Instrument

INSTRUMENTS = [
    ("forex", "EURUSD", "Euro / US Dollar"),
    ("forex", "GBPUSD", "British Pound / US Dollar"),
    ("forex", "USDJPY", "US Dollar / Japanese Yen"),
    ("forex", "USDCHF", "US Dollar / Swiss Franc"),
    ("forex", "AUDUSD", "Australian Dollar / US Dollar"),
    ("forex", "USDCAD", "US Dollar / Canadian Dollar"),
    ("forex", "GBPJPY", "British Pound / Japanese Yen"),
    ("crypto", "BTCUSD", "Bitcoin"),
    ("crypto", "ETHUSD", "Ethereum"),
    ("crypto", "SOLUSD", "Solana"),
    ("crypto", "BNBUSD", "BNB"),
    ("crypto", "XRPUSD", "XRP"),
    ("stocks", "AAPL", "Apple"),
    ("stocks", "MSFT", "Microsoft"),
    ("stocks", "NVDA", "Nvidia"),
    ("stocks", "TSLA", "Tesla"),
    ("stocks", "AMZN", "Amazon"),
    ("commodities", "XAUUSD", "Gold"),
    ("commodities", "XAGUSD", "Silver"),
    ("commodities", "WTIUSD", "Crude Oil (WTI)"),
    ("commodities", "NATGAS", "Natural Gas"),
    ("indices", "NAS100", "NASDAQ 100"),
    ("indices", "SPX500", "S&P 500"),
    ("indices", "US30", "Dow Jones"),
    ("indices", "UK100", "FTSE 100"),
    ("indices", "GER40", "DAX"),
]

# Our canonical symbol -> each provider's own symbol.
# Stocks use the same ticker everywhere, so they need no entry.
PROVIDER_SYMBOLS = {
    "BTCUSD": {"kraken": "XBTUSD"},
    "ETHUSD": {"kraken": "ETHUSD"},
    "SOLUSD": {"kraken": "SOLUSD"},
    "XRPUSD": {"kraken": "XRPUSD"},
    "EURUSD": {"yahoo": "EURUSD=X"},
    "GBPUSD": {"yahoo": "GBPUSD=X"},
    "USDJPY": {"yahoo": "USDJPY=X"},
    "USDCHF": {"yahoo": "USDCHF=X"},
    "AUDUSD": {"yahoo": "AUDUSD=X"},
    "USDCAD": {"yahoo": "USDCAD=X"},
    "GBPJPY": {"yahoo": "GBPJPY=X"},
    "XAUUSD": {"yahoo": "GC=F"},   # gold futures, not spot
    "XAGUSD": {"yahoo": "SI=F"},   # silver futures, not spot
    "WTIUSD": {"yahoo": "CL=F"},   # WTI crude futures
    "NATGAS": {"yahoo": "NG=F"},   # natural gas futures
    "NAS100": {"yahoo": "^NDX"},
    "SPX500": {"yahoo": "^GSPC"},
    "US30": {"yahoo": "^DJI"},
    "UK100": {"yahoo": "^FTSE"},
    "GER40": {"yahoo": "^GDAXI"},
}


class Command(BaseCommand):
    help = "Create or update the supported instruments."

    def handle(self, *args, **options):
        for market, symbol, name in INSTRUMENTS:
            defaults = {"name": name, "market": market}
            if symbol in PROVIDER_SYMBOLS:
                defaults["provider_symbols"] = PROVIDER_SYMBOLS[symbol]
            Instrument.objects.update_or_create(symbol=symbol, defaults=defaults)
        self.stdout.write(self.style.SUCCESS(f"{len(INSTRUMENTS)} instruments ready."))