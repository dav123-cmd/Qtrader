from datetime import datetime, timezone
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings

from market_data.models import Instrument
from technical_analysis.tests import MOCK_ONLY

from .decision import decide
from .market_modules import get_module
from .test_decision_helpers import LAST_CANDLE, NOW, make_evidence

UTC = timezone.utc


def at(year, month, day, hour=0, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def assess(market, symbol, when):
    return get_module(market).assess(SimpleNamespace(symbol=symbol, market=market), when)


class MarketModuleTests(SimpleTestCase):
    def test_all_five_modules_registered(self):
        for market in ("forex", "crypto", "stocks", "commodities", "indices"):
            self.assertIsNotNone(get_module(market), market)

    def test_forex_closed_on_saturday(self):
        view = assess("forex", "EURUSD", at(2026, 1, 10, 12))
        self.assertTrue(view["blockers"])
        self.assertFalse(view["facts"]["market_open"])

    def test_forex_overlap_note_and_no_blocker(self):
        view = assess("forex", "EURUSD", at(2026, 1, 6, 14))
        self.assertEqual(view["blockers"], [])
        self.assertTrue(view["facts"]["london_new_york_overlap"])
        self.assertTrue(any("overlap" in n for n in view["notes"]))

    def test_forex_off_session_warning(self):
        view = assess("forex", "EURUSD", at(2026, 1, 6, 2))
        self.assertTrue(any("main sessions" in w for w in view["warnings"]))

    def test_forex_jobs_report_warning_for_usd_pairs_only(self):
        usd = assess("forex", "EURUSD", at(2026, 1, 2, 13, 15))
        self.assertTrue(any("employment" in w for w in usd["warnings"]))
        cross = assess("forex", "GBPJPY", at(2026, 1, 2, 13, 15))
        self.assertFalse(any("employment" in w for w in cross["warnings"]))

    def test_crypto_weekend_and_altcoin_override(self):
        saturday = at(2026, 1, 10, 12)
        self.assertTrue(any("Weekend" in w for w in assess("crypto", "BTCUSD", saturday)["warnings"]))
        self.assertEqual(assess("crypto", "BTCUSD", saturday)["config_overrides"], {})
        self.assertEqual(assess("crypto", "SOLUSD", saturday)["config_overrides"], {"atr_stop_mult": 2.0})

    def test_stocks_closed_on_thanksgiving(self):
        view = assess("stocks", "AAPL", at(2026, 11, 26, 15))
        self.assertTrue(any("Thanksgiving" in b for b in view["blockers"]))

    def test_stocks_open_day_opening_warning_and_wide_stop(self):
        view = assess("stocks", "TSLA", at(2026, 1, 6, 14, 35))  # 09:35 New York
        self.assertEqual(view["blockers"], [])
        self.assertTrue(any("first 15 minutes" in w for w in view["warnings"]))
        self.assertEqual(view["config_overrides"], {"atr_stop_mult": 2.0})
        self.assertEqual(assess("stocks", "AAPL", at(2026, 1, 6, 15))["config_overrides"], {})

    def test_indices_us_closed_and_uk_hours(self):
        self.assertTrue(assess("indices", "SPX500", at(2026, 11, 26, 15))["blockers"])
        self.assertEqual(assess("indices", "UK100", at(2026, 1, 6, 10))["blockers"], [])
        self.assertTrue(assess("indices", "UK100", at(2026, 1, 6, 17))["blockers"])
        self.assertTrue(assess("indices", "GER40", at(2026, 1, 6, 7, 30))["blockers"])

    def test_commodities_break_reports_and_wide_stop(self):
        self.assertTrue(assess("commodities", "XAUUSD", at(2026, 1, 7, 22, 30))["blockers"])
        crude = assess("commodities", "WTIUSD", at(2026, 1, 7, 15, 45))
        self.assertEqual(crude["blockers"], [])
        self.assertTrue(any("crude inventory" in w for w in crude["warnings"]))
        self.assertEqual(assess("commodities", "NATGAS", at(2026, 1, 7, 15))["config_overrides"],
                         {"atr_stop_mult": 2.0})


class DecisionIntegrationTests(SimpleTestCase):
    def test_market_blocker_forces_no_trade_without_stale_duplicate(self):
        evidence = make_evidence()
        evidence["market_view"] = {
            "name": "stocks", "facts": {}, "notes": [], "warnings": [], "not_assessed": [],
            "blockers": ["The US stock market is not in its regular session (Thanksgiving Day)."],
            "config_overrides": {},
        }
        result = decide(evidence, now=at(2026, 1, 8, 12))  # far past the candle, so it is also stale
        self.assertEqual(result["action"], "NO TRADE")
        self.assertEqual(len(result["blockers"]), 1)
        self.assertIn("Thanksgiving", result["blockers"][0])

    def test_market_override_widens_stop(self):
        evidence = make_evidence()
        evidence["structure"]["last_swing_low"] = None  # force the ATR-based stop
        evidence["market_view"] = {"name": "crypto", "facts": {}, "notes": [], "warnings": [],
                                   "blockers": [], "not_assessed": [],
                                   "config_overrides": {"atr_stop_mult": 2.0}}
        plan = decide(evidence, now=NOW)["trade_plan"]
        self.assertEqual(plan["stop_loss"], 98.0)  # 100 minus 2.0 ATR

    def test_market_override_cannot_lower_min_rr(self):
        evidence = make_evidence()
        evidence["structure"]["last_swing_low"] = None
        evidence["structure"]["support_resistance"]["nearest_resistance"] = {"level": 101.8, "touches": 3}
        evidence["market_view"] = {"name": "x", "facts": {}, "notes": [], "warnings": [],
                                   "blockers": [], "not_assessed": [],
                                   "config_overrides": {"min_rr": 1.0}}
        self.assertEqual(decide(evidence, now=NOW)["action"], "HOLD")  # R:R is about 1.13


@override_settings(MARKET_DATA=MOCK_ONLY)
class MarketContextApiTests(TestCase):
    def test_decision_includes_market_context(self):
        cache.clear()
        user = get_user_model().objects.create_user("tester", "t@example.com", "a-long-test-password-1")
        Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")
        self.client.force_login(user)
        response = self.client.post("/api/central-ai/decide/", {"symbol": "EURUSD"},
                                    content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["market_context"]["name"], "forex")