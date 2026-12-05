import time
from io import StringIO
from types import SimpleNamespace
from unittest import mock

import pyotp
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from accounts import two_factor
from central_intelligence.models import Decision
from market_data.models import Instrument
from market_scanner.models import ScanResult, ScanRun
from paper_trading import service as paper_service
from paper_trading.models import PaperPosition, PaperSettings
from risk_management import service as risk_service
from risk_management.models import RiskAccount
from trade_execution.gates import OrderIntent
from trade_execution.models import BrokerConnection
from trade_execution.service import GateRejected
from trading_bots import mirror
from trading_bots.mirror import MIRROR_PHRASE
from trading_bots.models import BotDecisionLog, BotRules

User = get_user_model()
JSON = "application/json"
ON = {**settings.BROKERS, "ORDERS_ENABLED": True}
OFF = {**settings.BROKERS, "ORDERS_ENABLED": False}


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



def make_position(user, instrument, **kw):
    base = dict(user=user, instrument=instrument, side="long", status="working", source="scan", planned_entry=100.0,
                stop_loss=98.0, take_profit=104.0, units=10.0, planned_risk=20.0, signal_candle=timezone.now())
    base.update(kw)
    return PaperPosition.objects.create(**base)


@override_settings(BROKERS=ON)
class MirrorSettingsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_instruments", stdout=StringIO())

    def setUp(self):
        cache.clear()
        self.user = make_user()
        self.client.force_login(self.user)
        self.paper = BrokerConnection.objects.create(user=self.user, label="paper", mode=BrokerConnection.MODE_PAPER)
        self.readonly = BrokerConnection.objects.create(user=self.user, label="ro")

    def post(self, body):
        return self.client.post("/api/bots/mirror/", body, content_type=JSON)

    def good(self, **kw):
        body = {"enabled": True, "connection_id": self.paper.pk, "phrase": MIRROR_PHRASE, "code": "000000"}
        body.update(kw)
        return body

    def row(self):
        return BotRules.objects.filter(user=self.user).first()

    def test_state_is_off_by_default_and_lists_only_paper_mode_connections(self):
        data = self.client.get("/api/bots/").json()["mirror"]
        self.assertFalse(data["enabled"])
        self.assertEqual([c["label"] for c in data["eligible_connections"]], ["paper"])
        for key in ("caps", "orders_switch", "enable_phrase", "recent_orders"):
            self.assertIn(key, data)

    def test_enable_is_blocked_when_server_orders_are_off(self):
        secret = enable_2fa(self.user, self.client)
        with override_settings(BROKERS=OFF):
            resp = self.post(self.good(code=pyotp.TOTP(secret).now()))
        self.assertEqual(resp.status_code, 400)

    def test_enable_needs_the_exact_phrase(self):
        secret = enable_2fa(self.user, self.client)
        resp = self.post(self.good(phrase="enable alpaca mirror", code=pyotp.TOTP(secret).now()))
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(self.row() and self.row().mirror_alpaca)

    def test_enable_needs_two_factor(self):
        resp = self.post(self.good())
        self.assertEqual(resp.status_code, 400)
        self.assertIn("two-factor", resp.json()["detail"])

    def test_enable_rejects_a_wrong_code(self):
        enable_2fa(self.user, self.client)
        self.assertEqual(self.post(self.good()).status_code, 400)

    def test_enable_rejects_read_only_and_foreign_connections(self):
        secret = enable_2fa(self.user, self.client)
        stranger = BrokerConnection.objects.create(user=make_user("other"), label="x", mode=BrokerConnection.MODE_PAPER)
        for connection_id in (self.readonly.pk, stranger.pk, 99999, "abc"):
            resp = self.post(self.good(connection_id=connection_id, code=pyotp.TOTP(secret).at(int(time.time()) + 30)))
            self.assertEqual(resp.status_code, 400, connection_id)

    def test_enable_succeeds_with_phrase_code_and_connection(self):
        secret = enable_2fa(self.user, self.client)
        resp = self.post(self.good(code=pyotp.TOTP(secret).now()))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(self.row().mirror_alpaca)
        self.assertEqual(self.row().mirror_connection_id, self.paper.pk)

    def test_disable_is_instant(self):
        BotRules.objects.update_or_create(user=self.user, defaults={"mirror_alpaca": True, "mirror_connection": self.paper})
        resp = self.post({"enabled": False})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(self.row().mirror_alpaca)

    def test_turning_automation_off_also_turns_the_mirror_off(self):
        PaperSettings.objects.update_or_create(user=self.user, defaults={"automation_enabled": True})
        BotRules.objects.update_or_create(user=self.user, defaults={"mirror_alpaca": True, "mirror_connection": self.paper})
        resp = self.client.post("/api/bots/automation/", {"enabled": False}, content_type=JSON)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(self.row().mirror_alpaca)

    def test_kill_switch_blocks_enabling(self):
        secret = enable_2fa(self.user, self.client)
        risk_service.get_account(self.user)
        RiskAccount.objects.filter(user=self.user).update(kill_switch=True)
        resp = self.post(self.good(code=pyotp.TOTP(secret).now()))
        self.assertEqual(resp.status_code, 400)
        self.assertIn("kill switch", resp.json()["detail"])


class MirrorLogicTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_instruments", stdout=StringIO())
        cls.aapl = Instrument.objects.get(symbol="AAPL")
        cls.btc = Instrument.objects.filter(market="crypto").first()

    def setUp(self):
        cache.clear()
        self.user = make_user()
        self.conn = BrokerConnection.objects.create(user=self.user, label="paper", mode=BrokerConnection.MODE_PAPER)

    def switch_on(self):
        BotRules.objects.update_or_create(user=self.user, defaults={"mirror_alpaca": True, "mirror_connection": self.conn})

    def mirror_with(self, position, **submit_kwargs):
        open_window = mock.patch("trading_bots.mirror.us_session_likely_open", return_value=True)
        submit = mock.patch("trade_execution.service.submit_order", **submit_kwargs)
        with open_window, submit as patched:
            return mirror.mirror_position(self.user, position), patched

    def test_fit_quantity_scales_to_the_caps(self):
        intent = OrderIntent(symbol="AAPL", side="buy", qty=100, entry_hint=100.0, stop=98.0, target=104.0)
        self.assertEqual(mirror.fit_quantity(intent), 10)

    def test_fit_quantity_is_zero_when_one_share_does_not_fit(self):
        intent = OrderIntent(symbol="X", side="buy", qty=5, entry_hint=2000.0, stop=1990.0, target=2020.0)
        self.assertEqual(mirror.fit_quantity(intent), 0)

    def test_session_follows_the_market_calendar(self):
        from datetime import datetime, timezone as tz
        self.assertTrue(mirror.us_session_likely_open(datetime(2026, 12, 2, 16, 0, tzinfo=tz.utc)))    # Wednesday 11:00 New York
        self.assertFalse(mirror.us_session_likely_open(datetime(2026, 12, 2, 22, 0, tzinfo=tz.utc)))   # after hours
        self.assertFalse(mirror.us_session_likely_open(datetime(2026, 12, 5, 16, 0, tzinfo=tz.utc)))   # Saturday
        self.assertFalse(mirror.us_session_likely_open(datetime(2026, 11, 26, 16, 0, tzinfo=tz.utc)))  # Thanksgiving

    def test_mirror_is_off_unless_switched_on(self):
        self.assertEqual(mirror.mirror_position(self.user, make_position(self.user, self.aapl)), ("off", ""))

    def test_non_stock_orders_are_skipped(self):
        self.switch_on()
        (outcome, why), _ = self.mirror_with(make_position(self.user, self.btc), return_value=None)
        self.assertEqual(outcome, "mirror_skipped")
        self.assertIn("stock", why)

    def test_skips_when_the_us_market_is_likely_closed(self):
        self.switch_on()
        with mock.patch("trading_bots.mirror.us_session_likely_open", return_value=False):
            outcome, why = mirror.mirror_position(self.user, make_position(self.user, self.aapl))
        self.assertEqual(outcome, "mirror_skipped")
        self.assertIn("closed", why)

    def test_sends_a_scaled_order_marked_as_bot_mirror(self):
        self.switch_on()
        fake = SimpleNamespace(symbol="AAPL", qty=10, status="accepted", error="")
        (outcome, _), submit = self.mirror_with(make_position(self.user, self.aapl, units=100.0), return_value=fake)
        self.assertEqual(outcome, "mirror_sent")
        intent = submit.call_args.args[2]
        self.assertEqual((intent.qty, intent.source), (10, "bot_mirror"))

    def test_gate_rejection_becomes_a_skip_with_reasons(self):
        self.switch_on()
        (outcome, why), _ = self.mirror_with(make_position(self.user, self.aapl),
                                             side_effect=GateRejected(["Daily order limit (5) reached."]))
        self.assertEqual(outcome, "mirror_skipped")
        self.assertIn("Daily order limit", why)

    def test_broker_rejection_becomes_a_failure(self):
        self.switch_on()
        fake = SimpleNamespace(symbol="AAPL", qty=5, status="rejected", error="asset is not tradable")
        (outcome, why), _ = self.mirror_with(make_position(self.user, self.aapl), return_value=fake)
        self.assertEqual((outcome, why), ("mirror_failed", "asset is not tradable"))

    def test_unexpected_errors_never_escape(self):
        self.switch_on()
        (outcome, _), _ = self.mirror_with(make_position(self.user, self.aapl), side_effect=RuntimeError("boom"))
        self.assertEqual(outcome, "mirror_failed")


class MirrorIntegrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_instruments", stdout=StringIO())
        cls.aapl = Instrument.objects.get(symbol="AAPL")

    def setUp(self):
        cache.clear()
        self.user = make_user()
        PaperSettings.objects.update_or_create(user=self.user, defaults={"automation_enabled": True})

    def make_scan(self):
        run = ScanRun.objects.create(user=self.user, status="completed", finished_at=timezone.now())
        decision = Decision.objects.create(instrument=self.aapl, trade_timeframe="1h", action="BUY",
                                           evidence_score=0.9, payload={})
        ScanResult.objects.create(run=run, instrument=self.aapl, status="analysed", action="BUY",
                                  evidence_score=0.9, decision=decision)
        return run

    def outcomes(self):
        return list(BotDecisionLog.objects.order_by("id").values_list("outcome", flat=True))

    def test_automatic_orders_are_mirrored_and_logged(self):
        run = self.make_scan()
        with mock.patch.object(paper_service, "propose", return_value=SimpleNamespace(status="working")), \
                mock.patch("trading_bots.mirror.mirror_position", return_value=("mirror_sent", "AAPL x10 -> accepted")):
            paper_service.propose_from_scan(run)
        self.assertEqual(self.outcomes(), ["order_placed", "mirror_sent"])

    def test_pending_proposals_are_never_mirrored(self):
        run = self.make_scan()
        with mock.patch.object(paper_service, "propose", return_value=SimpleNamespace(status="pending")), \
                mock.patch("trading_bots.mirror.mirror_position") as mirrored:
            paper_service.propose_from_scan(run)
        mirrored.assert_not_called()
        self.assertEqual(self.outcomes(), ["proposal_created"])