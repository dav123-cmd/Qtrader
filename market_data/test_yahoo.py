from datetime import datetime, timezone
from unittest.mock import patch

import pandas as pd
from django.test import TestCase

from .constants import DataType, Market, Timeframe
from .providers.base import ProviderError
from .providers.registry import get_provider
from .providers.yahoo import YahooProvider

UTC = timezone.utc


def frame(index):
    n = len(index)
    base = [100 + i for i in range(n)]
    return pd.DataFrame({
        "Open": base,
        "High": [b + 2 for b in base],
        "Low": [b - 2 for b in base],
        "Close": [b + 1 for b in base],
        "Volume": [10] * n,
    }, index=index)


@patch("market_data.providers.yahoo.yf.Ticker")
class YahooProviderTests(TestCase):
    def test_hourly_converted_to_utc(self, ticker):
        index = pd.date_range("2026-01-05 14:30", periods=3, freq="1h", tz="America/New_York")
        ticker.return_value.history.return_value = frame(index)
        candles = YahooProvider().get_candles("AAPL", Timeframe.H1, limit=10)
        self.assertEqual(len(candles), 3)
        self.assertEqual(candles[0].timestamp, datetime(2026, 1, 5, 19, 30, tzinfo=UTC))
        self.assertEqual(ticker.return_value.history.call_args.kwargs["interval"], "1h")

    def test_forming_candle_is_dropped(self, ticker):
        now = pd.Timestamp.now(tz="UTC").floor("1h")
        index = pd.date_range(end=now, periods=5, freq="1h")
        ticker.return_value.history.return_value = frame(index)
        candles = YahooProvider().get_candles("EURUSD=X", Timeframe.H1, limit=10)
        self.assertEqual(len(candles), 4)

    def test_daily_stamped_at_utc_midnight(self, ticker):
        index = pd.date_range("2026-01-05", periods=3, freq="D", tz="America/New_York")
        ticker.return_value.history.return_value = frame(index)
        candles = YahooProvider().get_candles("AAPL", Timeframe.D1, limit=10)
        self.assertEqual([c.timestamp.day for c in candles], [5, 6, 7])
        self.assertTrue(all(c.timestamp.hour == 0 and c.timestamp.tzinfo is not None for c in candles))

    def test_four_hour_built_from_hourly(self, ticker):
        index = pd.date_range("2026-01-05 00:00", periods=8, freq="1h", tz="UTC")
        ticker.return_value.history.return_value = frame(index)
        candles = YahooProvider().get_candles("EURUSD=X", Timeframe.H4, limit=10)
        self.assertEqual(len(candles), 2)
        first = candles[0]
        self.assertEqual(first.timestamp, datetime(2026, 1, 5, 0, 0, tzinfo=UTC))
        self.assertEqual((first.open, first.high, first.low, first.close, first.volume),
                         (100, 105, 98, 104, 40))
        self.assertEqual(candles[1].timestamp, datetime(2026, 1, 5, 4, 0, tzinfo=UTC))

    def test_empty_frame_raises_provider_error(self, ticker):
        ticker.return_value.history.return_value = pd.DataFrame()
        with self.assertRaises(ProviderError):
            YahooProvider().get_candles("NOPE", Timeframe.H1)

    def test_quote_is_delayed_and_uses_last_close(self, ticker):
        index = pd.date_range("2026-01-05 10:00", periods=5, freq="1min", tz="UTC")
        ticker.return_value.history.return_value = frame(index)
        quote = YahooProvider().get_quote("EURUSD=X")
        self.assertEqual(quote.price, 105)  # last Close = 104 + 1
        self.assertEqual(quote.data_type, DataType.DELAYED)
        self.assertEqual(quote.timestamp, datetime(2026, 1, 5, 10, 4, tzinfo=UTC))


class RegistryTests(TestCase):
    def test_yahoo_registered_for_four_markets(self):
        provider = get_provider("yahoo")
        for market in (Market.FOREX, Market.STOCKS, Market.COMMODITIES, Market.INDICES):
            self.assertTrue(provider.supports(market))
        self.assertFalse(provider.supports(Market.CRYPTO))