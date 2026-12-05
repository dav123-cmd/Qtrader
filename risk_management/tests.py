from django.test import TestCase

# Create your tests here.
from datetime import date, datetime, timezone
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

from accounts.models import AuditLog
from ai_chatbot.parser import parse
from central_intelligence.risk import RISK_PER_TRADE_PCT, apply_risk_authority
from notifications.models import Notification

from .engine import AccountState, evaluate_trade
from .exposure import PositionExposure, exposures, register_position_provider, unregister_position_provider
from .limits import PROFILES, resolve_limits
from .models import RiskAccount
from .service import (RiskError, assess_decision, engage_kill_switch, get_account, record_trade_result,
                      reset_account, resume_trading, update_limits)

UTC = timezone.utc
NOW = datetime(2026, 1, 5, 12, 0, tzinfo=UTC)


def state(equity=10000.0, peak=None, day_start=None, streak=0, kill=False, reason=""):
    return AccountState(equity=equity, peak_equity=equity if peak is None else peak,
                        day_start_equity=equity if day_start is None else day_start,
                        consecutive_losses=streak, kill_switch=kill, kill_reason=reason)


def limits(profile="moderate", **overrides):
    return resolve_limits(profile, overrides)[0]


def pos(symbol, market, side="long", risk=10.0):
    return PositionExposure(symbol, market, side, risk)


def trade(account=None, lim=None, positions=(), symbol="EURUSD", market="forex", side="long",
          entry=1.0850, stop=1.0820):
    return evaluate_trade(symbol, market, side, entry, stop, account or state(), lim or limits(), list(positions))


def result_of(verdict, name):
    return next(c["result"] for c in verdict["checks"] if c["name"] == name)


class EngineTests(SimpleTestCase):
    def test_an_approved_trade_is_sized_from_the_risk_budget(self):
        verdict = trade()
        self.assertEqual((verdict["status"], verdict["approved"]), ("approved", True))
        sizing = verdict["sizing"]
        self.assertEqual(sizing["lots"], 0.33)                      # 0.3333 lots rounded down to a 0.01 step
        self.assertAlmostEqual(sizing["units"], 33000.0, places=0)
        self.assertAlmostEqual(sizing["risk_amount"], 99.0, places=1)
        self.assertLess(sizing["leverage"], 4)
        self.assertEqual(sizing["size_scale"], 1.0)

    def test_the_emergency_stop_rejects_everything(self):
        verdict = trade(account=state(kill=True, reason="Maximum drawdown reached"))
        self.assertEqual((verdict["status"], verdict["approved"]), ("rejected", False))
        self.assertIsNone(verdict["sizing"])
        self.assertIn("Emergency stop", verdict["reasons"][0])

    def test_drawdown_limit(self):
        rejected = trade(account=state(equity=8400.0, peak=10000.0, day_start=8400.0))
        self.assertEqual(rejected["status"], "rejected")
        self.assertIn("Maximum drawdown", rejected["reasons"][0])
        warned = trade(account=state(equity=8800.0, peak=10000.0, day_start=8800.0))
        self.assertTrue(warned["approved"])
        self.assertEqual(result_of(warned, "drawdown"), "warn")

    def test_daily_loss_limit(self):
        rejected = trade(account=state(equity=9550.0, peak=10000.0, day_start=10000.0))
        self.assertEqual(rejected["status"], "rejected")
        self.assertIn("Daily loss", rejected["reasons"][0])
        warned = trade(account=state(equity=9690.0, peak=10000.0, day_start=10000.0))
        self.assertTrue(warned["approved"])
        self.assertEqual(result_of(warned, "daily_loss"), "warn")

    def test_loss_streak_limit(self):
        rejected = trade(account=state(streak=4))
        self.assertEqual(rejected["status"], "rejected")
        self.assertIn("streak", rejected["reasons"][0])
        warned = trade(account=state(streak=3))
        self.assertTrue(warned["approved"])
        self.assertEqual(result_of(warned, "loss_streak"), "warn")

    def test_open_position_limit(self):
        spread_out = [pos("AAPL", "stocks"), pos("BTCUSD", "crypto"), pos("XAUUSD", "commodities"),
                      pos("WTIUSD", "commodities"), pos("UK100", "indices")]
        rejected = trade(positions=spread_out)
        self.assertEqual(rejected["status"], "rejected")
        self.assertIn("open positions", rejected["reasons"][0])
        warned = trade(positions=spread_out[:4])
        self.assertTrue(warned["approved"])
        self.assertEqual(result_of(warned, "open_positions"), "warn")

    def test_correlated_exposure(self):
        two = [pos("EURUSD", "forex"), pos("GBPUSD", "forex")]  # both are short USD
        blocked = trade(positions=two, symbol="AUDUSD", entry=0.65, stop=0.647)
        self.assertEqual(blocked["status"], "rejected")
        self.assertIn("short USD", blocked["reasons"][0])
        opposite = trade(positions=two, symbol="AUDUSD", side="short", entry=0.65, stop=0.653)
        self.assertTrue(opposite["approved"])  # short AUDUSD is long USD, which is not crowded
        cautious = trade(lim=limits("conservative"), positions=[pos("EURUSD", "forex")],
                         symbol="GBPUSD", entry=1.27, stop=1.267)
        self.assertEqual(cautious["status"], "rejected")

    def test_risk_budgets_scale_the_size_down(self):
        open_risk = trade(positions=[pos("XAUUSD", "commodities", risk=350.0)])
        self.assertEqual(open_risk["status"], "reduced")
        self.assertAlmostEqual(open_risk["size_scale"], 0.5, places=3)
        self.assertEqual(open_risk["sizing"]["lots"], 0.16)
        self.assertAlmostEqual(open_risk["sizing"]["risk_amount"], 48.0, places=1)

        exhausted = trade(positions=[pos("XAUUSD", "commodities", risk=390.0)])
        self.assertEqual(exhausted["status"], "rejected")
        self.assertIn("risk budget", exhausted["reasons"][0])

        realised_loss = trade(account=state(equity=9650.0, peak=10000.0, day_start=10000.0))
        self.assertEqual(realised_loss["status"], "reduced")
        self.assertAlmostEqual(realised_loss["size_scale"], 0.5181, places=3)

    def test_leverage_cap(self):
        reduced = trade(stop=1.0845)  # a 5 pip stop would need about 21.7x leverage
        self.assertEqual(reduced["status"], "reduced")
        self.assertEqual(reduced["sizing"]["lots"], 0.92)
        self.assertLessEqual(reduced["sizing"]["leverage"], 10.0)
        rejected = trade(stop=1.0849)  # a 1 pip stop would need over 100x
        self.assertEqual(rejected["status"], "rejected")
        self.assertIn("Leverage", rejected["reasons"][0])

    def test_minimum_sizes(self):
        tiny_forex = trade(account=state(equity=500.0), lim=limits("conservative"))
        self.assertEqual(tiny_forex["status"], "rejected")
        self.assertIn("minimum lot", tiny_forex["reasons"][0])
        no_share = trade(account=state(equity=1000.0), symbol="AAPL", market="stocks", entry=200.0, stop=180.0)
        self.assertEqual(no_share["status"], "rejected")
        self.assertIn("one share", no_share["reasons"][0])

    def test_cross_pairs_fail_closed(self):
        verdict = trade(symbol="GBPJPY", entry=190.0, stop=189.0)
        self.assertEqual(verdict["status"], "rejected")
        self.assertIn("conversion rate", verdict["reasons"][0])

    def test_invalid_trade_plans(self):
        for bad in (trade(stop=1.0900),                                   # a long with its stop above the entry
                    trade(stop=1.0850),                                   # no distance at all
                    trade(side="short", entry=1.0850, stop=1.0820)):      # a short with its stop below the entry
            self.assertEqual(bad["status"], "rejected")
            self.assertEqual(result_of(bad, "trade_plan"), "fail")
            self.assertIsNone(bad["sizing"])


class ExposureAndLimitsTests(SimpleTestCase):
    def test_exposures(self):
        self.assertEqual(exposures("EURUSD", "forex", "long"), [("EUR", 1), ("USD", -1)])
        self.assertEqual(exposures("EURUSD", "forex", "short"), [("EUR", -1), ("USD", 1)])
        self.assertEqual(exposures("BTCUSD", "crypto", "long"), [("crypto", 1)])
        self.assertEqual(exposures("AAPL", "stocks", "short"), [("us_equities", -1)])
        self.assertEqual(exposures("NAS100", "indices", "long"), [("us_equities", 1)])
        self.assertEqual(exposures("UK100", "indices", "long"), [("europe_equities", 1)])
        self.assertEqual(exposures("XAUUSD", "commodities", "long"), [("metals", 1)])
        self.assertEqual(exposures("NATGAS", "commodities", "long"), [("energy", 1)])
        self.assertEqual(exposures("XYZ", "other", "long"), [("XYZ", 1)])

    def test_limit_resolution_and_hard_caps(self):
        lim, clamped = resolve_limits("moderate", {"risk_per_trade_pct": 2.0, "max_open_positions": None})
        self.assertEqual((lim.risk_per_trade_pct, lim.max_open_positions, clamped), (2.0, 5, []))
        lim, clamped = resolve_limits("moderate", {"risk_per_trade_pct": 9.0})
        self.assertEqual((lim.risk_per_trade_pct, clamped), (3.0, ["risk_per_trade_pct"]))
        self.assertEqual(resolve_limits("nonsense")[0].risk_per_trade_pct, 0.5)
        self.assertEqual([PROFILES[p]["risk_per_trade_pct"] for p in ("conservative", "moderate", "aggressive")],
                         [0.5, 1.0, 2.0])
        self.assertEqual(RISK_PER_TRADE_PCT, {"conservative": 0.5, "moderate": 1.0, "aggressive": 2.0})


def buy_decision(**risk):
    return {"action": "BUY", "instrument": "EURUSD", "trade_timeframe": "1h",
            "trade_plan": {"entry": 1.085, "stop_loss": 1.082, "take_profit": 1.091, "risk_reward": 2.0},
            "blockers": [], "warnings": [], "explanation": "BUY setup", "risk": risk}


class AuthorityTests(SimpleTestCase):
    def test_a_rejected_trade_becomes_no_trade(self):
        decision = apply_risk_authority(buy_decision(status="rejected", reasons=["Daily loss limit reached"]))
        self.assertEqual(decision["action"], "NO TRADE")
        self.assertEqual(decision["setup_action"], "BUY")
        self.assertIsNone(decision["trade_plan"])
        self.assertEqual(decision["rejected_plan"]["entry"], 1.085)
        self.assertIn("The risk engine rejected this trade: Daily loss limit reached", decision["blockers"])
        self.assertTrue(decision["explanation"].startswith("NO TRADE on EURUSD (1h)"))

    def test_a_reduced_trade_keeps_its_action_with_a_warning(self):
        decision = apply_risk_authority(buy_decision(status="reduced", notes=["Risk budget limits this trade to 50%."]))
        self.assertEqual(decision["action"], "BUY")
        self.assertIsNotNone(decision["trade_plan"])
        self.assertIn("Risk engine reduced the position size: Risk budget limits this trade to 50%.", decision["warnings"])

        approved = apply_risk_authority(buy_decision(status="approved"))
        self.assertEqual((approved["action"], approved["warnings"]), ("BUY", []))
        hold = {"action": "HOLD", "risk": {"status": "not_applicable"}}
        self.assertEqual(apply_risk_authority(hold)["action"], "HOLD")


def make_user(name="tester", profile=None):
    user = get_user_model().objects.create_user(name, f"{name}@example.com", "a-long-test-password-1")
    if profile:
        user.risk_profile = profile
        user.save()
    return user


class ServiceTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def test_account_defaults_and_day_roll(self):
        account = get_account(self.user, NOW)
        self.assertEqual((account.equity, account.starting_equity, account.peak_equity, account.day_start_equity),
                         (10000.0,) * 4)
        self.assertEqual(account.day, date(2026, 1, 5))
        RiskAccount.objects.filter(pk=account.pk).update(equity=9000.0)
        same_day = get_account(self.user, datetime(2026, 1, 5, 20, tzinfo=UTC))
        self.assertEqual(same_day.day_start_equity, 10000.0)
        next_day = get_account(self.user, datetime(2026, 1, 6, 1, tzinfo=UTC))
        self.assertEqual((next_day.day_start_equity, next_day.day), (9000.0, date(2026, 1, 6)))

    def test_recording_results_updates_equity_peak_and_streak(self):
        self.assertEqual(record_trade_result(self.user, -100.0, NOW).consecutive_losses, 1)
        account = record_trade_result(self.user, -100.0, NOW)
        self.assertEqual((account.equity, account.consecutive_losses, account.peak_equity), (9800.0, 2, 10000.0))
        account = record_trade_result(self.user, 50.0, NOW)
        self.assertEqual((account.equity, account.consecutive_losses), (9850.0, 0))
        account = record_trade_result(self.user, 500.0, NOW)
        self.assertEqual((account.equity, account.peak_equity, account.kill_switch), (10350.0, 10350.0, False))

    def test_a_drawdown_breach_engages_the_emergency_stop(self):
        account = record_trade_result(self.user, -1100.0, NOW)  # 11% against the conservative limit of 10%
        self.assertTrue(account.kill_switch)
        self.assertIn("drawdown", account.kill_reason)
        self.assertTrue(Notification.objects.filter(user=self.user, kind="system", severity="critical").exists())
        self.assertTrue(AuditLog.objects.filter(action="risk_kill_switch_on").exists())

    def test_kill_switch_engage_and_resume_are_audited(self):
        self.assertTrue(engage_kill_switch(self.user, "manual test", ip="127.0.0.1"))
        self.assertFalse(engage_kill_switch(self.user, "second press"))
        self.assertEqual(get_account(self.user).kill_reason, "manual test")
        self.assertTrue(resume_trading(self.user))
        self.assertFalse(resume_trading(self.user))
        actions = list(AuditLog.objects.filter(action__startswith="risk_").order_by("id").values_list("action", flat=True))
        self.assertEqual(actions, ["risk_kill_switch_on", "risk_kill_switch_off"])

    def test_reset_account(self):
        RiskAccount.objects.filter(user=self.user).delete()
        get_account(self.user)
        RiskAccount.objects.filter(user=self.user).update(consecutive_losses=3, equity=7000.0)
        account = reset_account(self.user, 5000.0)
        self.assertEqual((account.equity, account.starting_equity, account.peak_equity, account.day_start_equity,
                          account.consecutive_losses), (5000.0, 5000.0, 5000.0, 5000.0, 0))
        for bad in (0, -5):
            with self.assertRaises(RiskError):
                reset_account(self.user, bad)

    def test_update_limits_validation(self):
        account = update_limits(self.user, {"risk_per_trade_pct": 0.8, "max_open_positions": 4, "max_leverage": None})
        self.assertEqual(account.limit_overrides, {"risk_per_trade_pct": 0.8, "max_open_positions": 4})
        for bad, text in (({"nope": 1}, "Unknown"), ({"risk_per_trade_pct": 0}, "greater than zero"),
                          ({"max_open_positions": 2.5}, "whole number"), ({"risk_per_trade_pct": "x"}, "number"),
                          ({"risk_per_trade_pct": True}, "number"), ({"risk_per_trade_pct": 5}, "hard cap")):
            with self.assertRaisesMessage(RiskError, text):
                update_limits(self.user, bad)
        self.assertEqual(update_limits(self.user, {}).limit_overrides, {})

    def test_assess_decision_for_users_and_stateless_callers(self):
        result = assess_decision(buy_decision() | {"market": "forex"}, self.user)
        self.assertEqual(result["status"], "approved")           # conservative: 0.5% of 10,000 is 50
        self.assertEqual(result["sizing"]["lots"], 0.16)
        self.assertFalse(result["execution_authorized"])
        self.assertEqual(result["max_risk_per_trade_pct"], 0.5)
        self.assertAlmostEqual(result["stop_distance_pct"], 0.2765, places=3)
        self.assertIn("APPROVED", result["note"])

        no_trade = assess_decision({"action": "NO TRADE", "trade_plan": None}, self.user)
        self.assertEqual((no_trade["status"], no_trade["approved"], no_trade["stop_distance_pct"]),
                         ("not_applicable", False, None))

        RiskAccount.objects.all().delete()
        stateless = assess_decision(buy_decision() | {"market": "forex"}, SimpleNamespace(risk_profile="moderate"))
        self.assertEqual((stateless["status"], stateless["max_risk_per_trade_pct"], stateless["sizing"]["lots"]),
                         ("approved", 1.0, 0.33))
        self.assertEqual(RiskAccount.objects.count(), 0)         # nothing is saved for stateless callers

    def test_position_providers_feed_the_engine(self):
        crowded = [pos("AAPL", "stocks"), pos("BTCUSD", "crypto"), pos("XAUUSD", "commodities"),
                   pos("WTIUSD", "commodities"), pos("UK100", "indices")]

        def provider(user):
            return crowded

        register_position_provider(provider)
        self.addCleanup(unregister_position_provider, provider)
        result = assess_decision(buy_decision() | {"market": "forex"}, self.user)
        self.assertEqual(result["status"], "rejected")           # conservative allows 3 open positions
        self.assertIn("open positions", result["reasons"][0])
        self.assertEqual(result["usage"]["open_positions"], 5)


class ApiTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def put(self, url, data):
        return self.client.put(url, data, content_type="application/json")

    def post(self, url, data=None):
        return self.client.post(url, data or {}, content_type="application/json")

    def test_overview_requires_login_and_returns_state(self):
        self.assertEqual(self.client.get("/api/risk/").status_code, 403)
        self.client.force_login(self.user)
        body = self.client.get("/api/risk/").json()
        self.assertEqual((body["profile"], body["account"]["equity"], body["kill_switch"]["active"]),
                         ("conservative", 10000.0, False))
        self.assertEqual((body["limits"]["risk_per_trade_pct"], body["positions"]), (0.5, []))
        self.assertEqual(body["hard_caps"]["max_leverage"], 30.0)

    def test_emergency_stop_and_resume(self):
        self.client.force_login(self.user)
        self.assertTrue(self.post("/api/risk/emergency-stop/").json()["kill_switch"]["active"])
        self.assertEqual(self.post("/api/risk/resume/").status_code, 400)               # no confirmation
        self.assertEqual(self.post("/api/risk/resume/", {"confirm": "yes"}).status_code, 400)
        self.assertFalse(self.post("/api/risk/resume/", {"confirm": True}).json()["kill_switch"]["active"])

    def test_account_reset_needs_confirmation(self):
        self.client.force_login(self.user)
        self.assertEqual(self.post("/api/risk/account/", {"equity": 5000}).status_code, 400)
        for bad in ({"equity": -1}, {"equity": "abc"}, {"equity": True}):
            self.assertEqual(self.post("/api/risk/account/", {**bad, "confirm": True}).status_code, 400)
        body = self.post("/api/risk/account/", {"equity": 5000, "confirm": True}).json()
        self.assertEqual(body["account"]["equity"], 5000.0)

    def test_limits_endpoint(self):
        self.client.force_login(self.user)
        body = self.put("/api/risk/limits/", {"overrides": {"risk_per_trade_pct": 0.4}}).json()
        self.assertEqual((body["limits"]["risk_per_trade_pct"], body["overrides"]), (0.4, {"risk_per_trade_pct": 0.4}))
        self.assertEqual(self.put("/api/risk/limits/", {"overrides": {"risk_per_trade_pct": 5}}).status_code, 400)
        self.assertEqual(self.put("/api/risk/limits/", {"overrides": "nope"}).status_code, 400)
        self.assertEqual(self.put("/api/risk/limits/", {"overrides": {}}).json()["overrides"], {})

    def test_reset_streak(self):
        self.client.force_login(self.user)
        get_account(self.user)
        RiskAccount.objects.filter(user=self.user).update(consecutive_losses=3)
        self.assertEqual(self.post("/api/risk/reset-streak/").json()["account"]["consecutive_losses"], 0)


CATALOG = [("EURUSD", "Euro / US Dollar", "forex")]


class ChatParserTests(SimpleTestCase):
    def test_risk_intents(self):
        for text in ("Emergency stop", "stop trading now", "Please activate the kill switch"):
            self.assertEqual(parse(text, CATALOG).intent, "emergency_stop", text)
        for text in ("what happens if I stop trading", "I will stop trading on Fridays"):
            self.assertNotEqual(parse(text, CATALOG).intent, "emergency_stop", text)
        for text in ("Show my risk limits", "What is my risk status?"):
            self.assertEqual(parse(text, CATALOG).intent, "risk_status", text)
        self.assertEqual(parse("Position size for EURUSD balance 10000 risk 1% entry 1.0850 stop 1.0820",
                               CATALOG).intent, "position_size")


@override_settings(CHATBOT={"RESPONDER": "rule"})
class ChatIntegrationTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def say(self, text):
        return self.client.post("/api/chat/message/", {"text": text}, content_type="application/json") \
            .json()["reply"]["content"]

    def test_risk_status(self):
        reply = self.say("Show my risk limits")
        self.assertIn("Risk status (profile conservative)", reply)
        self.assertIn("Trading: ENABLED", reply)
        self.assertIn("Risk per trade 0.5%", reply)

    def test_emergency_stop_from_chat(self):
        self.assertIn("Emergency stop is ON.", self.say("Emergency stop"))
        self.assertTrue(get_account(self.user).kill_switch)
        self.assertIn("already ON", self.say("Emergency stop"))
        self.assertIn("STOPPED", self.say("Show my risk limits"))