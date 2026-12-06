import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.shortcuts import resolve_url
from django.test import Client, SimpleTestCase, TestCase

User = get_user_model()
VENDOR = Path(settings.BASE_DIR) / "static" / "vendor" / "lightweight-charts.standalone.production.js"


class LiveChartTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="trader", email="t@example.com",
                                             password="correct-horse-battery-1")
        self.client.force_login(self.user)

    def test_csp_allows_the_kraken_websocket(self):
        resp = Client().get(resolve_url(settings.LOGIN_URL))
        self.assertIn("wss://ws.kraken.com", resp["Content-Security-Policy"])

    def test_every_market_page_loads_the_live_chart_with_attribution(self):
        for slug in ("forex", "crypto", "stocks", "commodities", "indices"):
            with self.subTest(market=slug):
                resp = self.client.get(f"/{slug}/")
                self.assertContains(resp, "live-chart.js")
                self.assertContains(resp, "lightweight-charts.standalone.production.js")
                self.assertContains(resp, "tradingview.com")

    def test_overview_has_instrument_and_timeframe_pickers(self):
        resp = self.client.get("/")
        self.assertContains(resp, 'id="priceSymbol"')
        self.assertContains(resp, 'id="priceTimeframe"')

    def test_non_crypto_pages_offer_a_refresh_interval_picker(self):
        self.assertContains(self.client.get("/forex/"), 'id="livePoll"')

        
class FileChecks(SimpleTestCase):
    def test_vendor_library_was_downloaded(self):
        self.assertTrue(VENDOR.exists(), "Run the Invoke-WebRequest download from Step 4a.")
        self.assertGreater(VENDOR.stat().st_size, 50_000)

    def test_live_script_supports_both_feeds(self):
        text = (Path(settings.BASE_DIR) / "static" / "js" / "live-chart.js").read_text(encoding="utf-8")
        self.assertIn("wss://ws.kraken.com", text)
        self.assertIn("/api/market-data/quote/", text)

    def test_market_template_divs_are_balanced(self):
        text = (Path(settings.BASE_DIR) / "templates" / "dashboard" / "market.html").read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r"<div[\s>]", text)), len(re.findall(r"</div>", text)))

    

    def test_live_script_limits_the_refresh_choices(self):
        text = (Path(settings.BASE_DIR) / "static" / "js" / "live-chart.js").read_text(encoding="utf-8")
        self.assertIn("[5000, 10000, 15000, 30000]", text)
        self.assertIn("qtx_live_poll_ms", text)