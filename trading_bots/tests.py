from django.test import TestCase

# Create your tests here.
import time
from io import StringIO

import pyotp
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from accounts import two_factor
from market_data.models import Instrument
from paper_trading.models import PaperPosition, PaperSettings
from risk_management import service as risk_service
from risk_management.models import RiskAccount
from trading_bots.data import ENABLE_PHRASE
from trading_journal.models import JournalEntry
from trading_strategies.models import StrategyVersion
from trading_bots.models import BotRules

User = get_user_model()
JSON = "application/json"


def make_user(name="trader"):
    return User.objects.create_user(username=name, email=f"{name}@example.com", password="correct-horse-battery-1")

def enable_2fa(user, client=None):
    t0 = time.time() - 120
    secret = two_factor.begin_setup(user)["secret"]
    two_factor.confirm_setup(user, pyotp.TOTP(secret).at(int(t0)), now=t0)
    if client is not None:  # the logged-in test client has not typed a code, so mark its session verified
        session = client.session
        session["2fa_ok"] = True
        session.save()
    return secret



def make_position(user, instrument, source="scan", status="open"):
    return PaperPosition.objects.create(
        user=user, instrument=instrument, side="long", status=status, source=source, planned_entry=100.0,
        stop_loss=98.0, take_profit=104.0, units=10.0, planned_risk=20.0, signal_candle=timezone.now())


class BotsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_instruments", stdout=StringIO())
        cls.aapl = Instrument.objects.get(symbol="AAPL")

    def setUp(self):
        cache.clear()
        self.user = make_user()
        self.client.force_login(self.user)

    def post(self, body):
        return self.client.post("/api/bots/automation/", body, content_type=JSON)

    def enabled(self):
        row = PaperSettings.objects.filter(user=self.user).first()
        return bool(row and row.automation_enabled)

    def test_state_requires_login(self):
        self.client.logout()
        self.assertIn(self.client.get("/api/bots/").status_code, (401, 403))

    def test_state_defaults(self):
        data = self.client.get("/api/bots/").json()
        self.assertFalse(data["automation"]["enabled"])
        self.assertFalse(data["kill_switch"]["engaged"])
        self.assertFalse(data["alpaca_automation"])
        self.assertFalse(data["mirror"]["enabled"])
        self.assertEqual(data["enable_phrase"], ENABLE_PHRASE)
        self.assertEqual(set(data["results"]), {"from_scans", "manual"})

    def test_validated_strategies_use_latest_version_per_variant(self):
        base = dict(stop_mult=1.5, target_rr=2.0, horizon=24)
        StrategyVersion.objects.create(key="breakout", variant="default", name="Breakout", status="validated", **base)
        StrategyVersion.objects.create(key="breakout", variant="default", name="Breakout", status="retired", **base)
        StrategyVersion.objects.create(key="trend", variant="default", name="Trend", status="validated", **base)
        names = [s["name"] for s in self.client.get("/api/bots/").json()["validated_strategies"]]
        self.assertEqual(names, ["Trend"])

    def test_results_split_scan_and_manual(self):
        for source, pnl in (("scan", 20.0), ("scan", -10.0), ("manual", 5.0)):
            position = make_position(self.user, self.aapl, source=source, status="closed")
            JournalEntry.objects.create(
                user=self.user, position=position, symbol="AAPL", market="stocks", side="long", source=source,
                ai_action="BUY", exit_reason="target", stop_loss=98.0, take_profit=104.0, units=10.0, pnl=pnl,
                r_multiple=pnl / 10, exit_time=timezone.now())
        results = self.client.get("/api/bots/").json()["results"]
        self.assertEqual((results["from_scans"]["trades"], results["manual"]["trades"]), (2, 1))

    def test_activity_lists_only_scan_positions(self):
        make_position(self.user, self.aapl, source="scan")
        make_position(self.user, self.aapl, source="manual")
        activity = self.client.get("/api/bots/").json()["activity"]
        self.assertEqual(len(activity), 1)
        self.assertEqual(activity[0]["symbol"], "AAPL")

    def test_turning_off_needs_no_code(self):
        PaperSettings.objects.update_or_create(user=self.user, defaults={"automation_enabled": True})
        BotRules.objects.create(user=self.user, mirror_alpaca=True)
        self.assertEqual(self.post({"enabled": False}).status_code, 200)
        self.assertFalse(self.enabled())
        self.assertFalse(BotRules.objects.get(user=self.user).mirror_alpaca)

    def test_enable_needs_the_exact_phrase(self):
        secret = enable_2fa(self.user, self.client)
        resp = self.post({"enabled": True, "phrase": "enable paper automation", "code": pyotp.TOTP(secret).now()})
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(self.enabled())

    def test_enable_needs_two_factor_to_be_set_up(self):
        resp = self.post({"enabled": True, "phrase": ENABLE_PHRASE, "code": "123456"})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("two-factor", resp.json()["detail"])

    def test_wrong_code_does_not_enable(self):
        enable_2fa(self.user, self.client)
        resp = self.post({"enabled": True, "phrase": ENABLE_PHRASE, "code": "000000"})
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(self.enabled())

    def test_correct_phrase_and_code_enable_automation(self):
        secret = enable_2fa(self.user, self.client)
        resp = self.post({"enabled": True, "phrase": ENABLE_PHRASE, "code": pyotp.TOTP(secret).now()})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["automation"]["enabled"])
        self.assertTrue(self.enabled())

    def test_kill_switch_blocks_enabling(self):
        secret = enable_2fa(self.user, self.client)
        risk_service.get_account(self.user)
        RiskAccount.objects.filter(user=self.user).update(kill_switch=True)
        resp = self.post({"enabled": True, "phrase": ENABLE_PHRASE, "code": pyotp.TOTP(secret).now()})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("kill switch", resp.json()["detail"])

    def test_invalid_enabled_value_is_rejected(self):
        self.assertEqual(self.post({"enabled": "yes"}).status_code, 400)