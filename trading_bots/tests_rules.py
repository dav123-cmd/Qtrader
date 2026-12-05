from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from accounts.models import AuditLog
from central_intelligence.models import Decision
from market_data.models import Instrument
from market_scanner.models import ScanResult, ScanRun
from paper_trading import service as paper_service
from paper_trading.models import PaperPosition, PaperSettings
from trading_bots import rules
from trading_bots.models import BotRules

User = get_user_model()
JSON = "application/json"


def make_user(name="trader"):
    return User.objects.create_user(username=name, email=f"{name}@example.com", password="correct-horse-battery-1")


def make_position(user, instrument, source, status):
    return PaperPosition.objects.create(
        user=user, instrument=instrument, side="long", status=status, source=source, planned_entry=100.0,
        stop_loss=98.0, take_profit=104.0, units=10.0, planned_risk=20.0, signal_candle=timezone.now())


class BotRulesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_instruments", stdout=StringIO())
        cls.aapl = Instrument.objects.get(symbol="AAPL")
        cls.btc = Instrument.objects.filter(market="crypto").first()

    def setUp(self):
        cache.clear()
        self.user = make_user()

    def make_scan(self, *instruments):
        run = ScanRun.objects.create(user=self.user, status="completed")
        for inst in instruments:
            decision = Decision.objects.create(instrument=inst, trade_timeframe="1h", action="BUY",
                                               evidence_score=0.9, payload={})
            ScanResult.objects.create(run=run, instrument=inst, status="analysed", action="BUY",
                                      evidence_score=0.9, decision=decision)
        return run

    def test_defaults(self):
        r = rules.effective_rules(self.user)
        self.assertEqual(r["min_evidence"], rules.global_min_evidence())
        self.assertEqual((r["max_open_auto"], r["allowed_markets"]), (3, rules.ALL_MARKETS))

    def test_stored_value_below_the_floor_is_clamped(self):
        BotRules.objects.create(user=self.user, min_evidence=0.5)
        self.assertEqual(rules.effective_rules(self.user)["min_evidence"], rules.global_min_evidence())

    def test_update_rejects_bad_min_evidence(self):
        for bad in (0.1, 1.5, "high", True):
            with self.assertRaises(rules.RulesError):
                rules.update_rules(self.user, {"min_evidence": bad})

    def test_update_rejects_bad_limits_and_markets(self):
        for data in ({"max_open_auto": 0}, {"max_open_auto": 11}, {"max_open_auto": "3"},
                     {"allowed_markets": ["moon"]}, {"allowed_markets": "crypto"}):
            with self.assertRaises(rules.RulesError):
                rules.update_rules(self.user, data)

    def test_update_saves_and_writes_an_audit_entry(self):
        rules.update_rules(self.user, {"min_evidence": 0.8, "max_open_auto": 2, "allowed_markets": ["crypto", "stocks"]})
        r = rules.effective_rules(self.user)
        self.assertEqual((r["min_evidence"], r["max_open_auto"], r["allowed_markets"]), (0.8, 2, ["crypto", "stocks"]))
        self.assertTrue(AuditLog.objects.filter(user=self.user, action="bot_rules").exists())

    def test_gate_blocks_weak_evidence(self):
        ok, why = rules.automation_gate(self.user, self.aapl, rules.global_min_evidence() - 0.01)
        self.assertFalse(ok)
        self.assertIn("evidence", why)

    def test_gate_blocks_a_market_that_is_not_allowed(self):
        rules.update_rules(self.user, {"allowed_markets": ["crypto"]})
        ok, why = rules.automation_gate(self.user, self.aapl, 0.95)
        self.assertFalse(ok)
        self.assertIn("market", why)

    def test_gate_blocks_when_there_are_too_many_bot_positions(self):
        rules.update_rules(self.user, {"max_open_auto": 2})
        make_position(self.user, self.aapl, "scan", "open")
        make_position(self.user, self.btc, "scan", "working")
        make_position(self.user, self.aapl, "manual", "open")  # manual positions do not count
        ok, why = rules.automation_gate(self.user, self.aapl, 0.95)
        self.assertFalse(ok)
        self.assertIn("active", why)

    def test_gate_allows_a_good_candidate(self):
        self.assertEqual(rules.automation_gate(self.user, self.aapl, 0.95), (True, ""))

    def test_rules_api_updates_and_returns_state(self):
        self.client.force_login(self.user)
        resp = self.client.put("/api/bots/rules/", {"min_evidence": 0.85, "max_open_auto": 2,
                                                     "allowed_markets": ["crypto"]}, content_type=JSON)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["bot_rules"]["max_open_auto"], 2)

    def test_rules_api_rejects_bad_input(self):
        self.client.force_login(self.user)
        resp = self.client.put("/api/bots/rules/", {"max_open_auto": 99}, content_type=JSON)
        self.assertEqual(resp.status_code, 400)

    def test_state_includes_bot_rules(self):
        self.client.force_login(self.user)
        self.assertIn("allowed_markets", self.client.get("/api/bots/").json()["bot_rules"])

    def test_propose_from_scan_applies_bot_rules_when_automation_is_on(self):
        PaperSettings.objects.update_or_create(user=self.user, defaults={"automation_enabled": True})
        rules.update_rules(self.user, {"allowed_markets": ["stocks"]})
        run = self.make_scan(self.aapl, self.btc)
        with mock.patch.object(paper_service, "propose", return_value=object()) as propose:
            paper_service.propose_from_scan(run)
        self.assertEqual([c.args[1].instrument.symbol for c in propose.call_args_list], ["AAPL"])

    def test_propose_from_scan_ignores_bot_rules_when_automation_is_off(self):
        rules.update_rules(self.user, {"allowed_markets": ["stocks"]})
        run = self.make_scan(self.aapl, self.btc)
        with mock.patch.object(paper_service, "propose", return_value=object()) as propose:
            paper_service.propose_from_scan(run)
        self.assertEqual(propose.call_count, 2)