from django.test import TestCase

# Create your tests here.
from datetime import datetime, timedelta, timezone

from django.core.cache import cache
from django.test import TestCase, override_settings

from .constants import DataType, Market, Timeframe
from .models import Candle, Instrument, ProviderHealth
from .providers import registry
from .providers.base import BaseProvider, ProviderError
from .providers.mock import MockProvider
from .services import MarketDataService
from .timeutils import to_utc
from .types import CandleData
from .validation import validate_candles

UTC = timezone.utc
MOCK_ONLY = {
    "PROVIDERS": {m: "mock" for m in ("forex", "crypto", "stocks", "commodities", "indices")},
    "CACHE_SECONDS": {"1h": 300},
}

def candle(minute, o=10, h=12, l=9, c=11, v=100):
    ts = datetime(2026, 1, 1, 0, 0, tzinfo=UTC) + timedelta(minutes=minute)
    return CandleData(ts, o, h, l, c, v)


class TimeUtilsTests(TestCase):
    def test_variants_all_become_utc(self):
        expected = datetime(2026, 1, 1, tzinfo=UTC)
        self.assertEqual(to_utc("2026-01-01T00:00:00Z"), expected)
        self.assertEqual(to_utc(int(expected.timestamp())), expected)
        self.assertEqual(to_utc(int(expected.timestamp() * 1000)), expected)
        self.assertEqual(to_utc(datetime(2026, 1, 1)), expected)
        self.assertEqual(to_utc("2026-01-01T03:00:00+03:00"), expected)


class ValidationTests(TestCase):
    def test_bad_candles_are_dropped_and_reported(self):
        candles = [candle(0), candle(1, h=5), candle(2, v=-1), candle(3)]
        cleaned, report = validate_candles(candles, Timeframe.M1)
        self.assertEqual(len(cleaned), 2)
        self.assertEqual(len(report.issues), 2)

    def test_duplicates_removed_and_sorted(self):
        cleaned, report = validate_candles([candle(2), candle(1), candle(1)], Timeframe.M1)
        self.assertEqual([c.timestamp.minute for c in cleaned], [1, 2])
        self.assertFalse(report.ok)

    def test_gap_detection(self):
        _, report = validate_candles([candle(0), candle(1), candle(5)], Timeframe.M1)
        self.assertEqual(report.gaps[0]["missing"], 3)


class FailingProvider(BaseProvider):
    name = "failing"
    supported_markets = (Market.CRYPTO,)
    data_type = DataType.LIVE

    def get_candles(self, symbol, timeframe, limit=500, end=None):
        raise RuntimeError("boom")

    def get_quote(self, symbol):
        raise RuntimeError("boom")

@override_settings(MARKET_DATA=MOCK_ONLY)
class ServiceTests(TestCase):
    def setUp(self):
        cache.clear()
        self.instrument = Instrument.objects.create(
            symbol="EURUSD", name="Euro / US Dollar", market="forex"
        )

    def test_mock_candles_are_valid_labelled_stored_and_cached(self):
        service = MarketDataService()
        result = service.get_candles(self.instrument, "1h", limit=50)
        self.assertEqual(len(result.candles), 50)
        self.assertEqual(result.data_type, "sample")
        self.assertEqual(result.source, "mock")
        self.assertTrue(result.report.ok)
        self.assertEqual(result.report.gaps, [])
        self.assertFalse(result.from_cache)
        self.assertEqual(Candle.objects.count(), 50)
        self.assertTrue(ProviderHealth.objects.get(provider="mock").is_healthy)

        again = service.get_candles(self.instrument, "1h", limit=50)
        self.assertTrue(again.from_cache)

    def test_restoring_same_candles_does_not_duplicate_rows(self):
        service = MarketDataService()
        service.get_candles(self.instrument, "1h", limit=20, use_cache=False)
        service.get_candles(self.instrument, "1h", limit=20, use_cache=False)
        self.assertEqual(Candle.objects.count(), 20)

    @override_settings(MARKET_DATA={"PROVIDERS": {"crypto": "failing"},
                                    "CACHE_SECONDS": {"1h": 60}})
    def test_provider_failure_is_recorded(self):
        registry.register(FailingProvider())
        btc = Instrument.objects.create(symbol="BTCUSD", name="Bitcoin", market="crypto")
        with self.assertRaises(ProviderError):
            MarketDataService().get_candles(btc, "1h", limit=10)
        health = ProviderHealth.objects.get(provider="failing")
        self.assertFalse(health.is_healthy)
        self.assertEqual(health.consecutive_failures, 1)