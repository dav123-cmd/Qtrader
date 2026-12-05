from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import TestCase, override_settings

from .constants import Timeframe
from .models import Instrument, ProviderHealth
from .providers.base import ProviderError, SymbolNotSupported
from .providers.kraken import KrakenProvider
from .services import MarketDataService


def fake_response(payload):
    resp = MagicMock()
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


OHLC = {"error": [], "result": {
    "XXBTZUSD": [
        [1767225600, "100.0", "110.0", "95.0", "105.0", "102.0", "12.5", 40],
        [1767229200, "105.0", "112.0", "100.0", "108.0", "106.0", "9.0", 31],
        [1767232800, "108.0", "109.0", "107.0", "108.5", "108.2", "1.0", 5],
    ],
    "last": 1767229200,
}}
UNKNOWN_PAIR = {"error": ["EQuery:Unknown asset pair"], "result": {}}


class KrakenProviderTests(TestCase):
    @patch("market_data.providers.kraken.requests.get")
    def test_drops_forming_candle_and_parses(self, get):
        get.return_value = fake_response(OHLC)
        candles = KrakenProvider().get_candles("XBTUSD", Timeframe.H1, limit=10)
        self.assertEqual(len(candles), 2)  # third row is still forming
        self.assertEqual((candles[0].open, candles[0].close, candles[0].volume), (100.0, 105.0, 12.5))
        self.assertIsNotNone(candles[0].timestamp.tzinfo)
        self.assertEqual(get.call_args.kwargs["params"]["interval"], 60)

    @patch("market_data.providers.kraken.requests.get")
    def test_unknown_pair_raises_symbol_not_supported(self, get):
        get.return_value = fake_response(UNKNOWN_PAIR)
        with self.assertRaises(SymbolNotSupported):
            KrakenProvider().get_candles("BNBUSD", Timeframe.H1)

    @patch("market_data.providers.kraken.requests.get")
    def test_other_errors_are_provider_errors(self, get):
        get.return_value = fake_response({"error": ["EGeneral:Too many requests"], "result": {}})
        with self.assertRaises(ProviderError) as ctx:
            KrakenProvider().get_candles("XBTUSD", Timeframe.H1)
        self.assertNotIsInstance(ctx.exception, SymbolNotSupported)

    @patch("market_data.providers.kraken.requests.get")
    def test_quote(self, get):
        get.return_value = fake_response({"error": [], "result": {"XXBTZUSD": {
            "a": ["101.0", "1", "1.000"], "b": ["100.0", "1", "1.000"], "c": ["100.5", "0.1"],
        }}})
        q = KrakenProvider().get_quote("XBTUSD")
        self.assertEqual((q.price, q.bid, q.ask), (100.5, 100.0, 101.0))
        self.assertEqual(q.data_type.value, "live")


@override_settings(MARKET_DATA={"PROVIDERS": {"crypto": "kraken"}, "CACHE_SECONDS": {"1h": 60}})
class KrakenServiceTests(TestCase):
    def setUp(self):
        cache.clear()

    @patch("market_data.providers.kraken.requests.get")
    def test_unsupported_symbol_does_not_mark_provider_unhealthy(self, get):
        get.return_value = fake_response(UNKNOWN_PAIR)
        bnb = Instrument.objects.create(symbol="BNBUSD", name="BNB", market="crypto")
        with self.assertRaises(SymbolNotSupported):
            MarketDataService().get_candles(bnb, "1h", limit=10)
        self.assertFalse(ProviderHealth.objects.filter(provider="kraken").exists())