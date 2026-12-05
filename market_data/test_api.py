from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.test import TestCase, override_settings

from market_data.tests import MOCK_ONLY
from .models import Instrument

@override_settings(MARKET_DATA=MOCK_ONLY)
class CandlesApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            "tester", "tester@example.com", "a-long-test-password-1"
        )
        Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")

    def test_requires_login(self):
        response = self.client.get("/api/market-data/candles/?symbol=EURUSD")
        self.assertEqual(response.status_code, 403)

    def test_candles_ok(self):
        self.client.force_login(self.user)
        response = self.client.get("/api/market-data/candles/?symbol=EURUSD&timeframe=1h&limit=30")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["data_type"], "sample")  # forex is still on the mock provider
        self.assertEqual(len(body["candles"]), 30)

    def test_bad_timeframe(self):
        self.client.force_login(self.user)
        response = self.client.get("/api/market-data/candles/?symbol=EURUSD&timeframe=7m")
        self.assertEqual(response.status_code, 400)

    def test_unknown_symbol(self):
        self.client.force_login(self.user)
        response = self.client.get("/api/market-data/candles/?symbol=NOPE")
        self.assertEqual(response.status_code, 404)