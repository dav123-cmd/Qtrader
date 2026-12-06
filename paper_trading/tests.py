from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

from ai_chatbot.models import Conversation, Message
from ai_chatbot.parser import parse
from central_intelligence.models import Decision
from market_data.models import Instrument
from market_data.types import CandleData
from market_scanner.models import ScanResult, ScanRun
from notifications.models import Notification
from risk_management.exposure import _providers, open_positions
from risk_management.models import RiskAccount
from risk_management.service import assess_decision, engage_kill_switch, get_account, update_limits
from risk_management.sizing import CalculationError
from trading_journal.models import JournalEntry

from .engine import pnl_usd, simulate_position
from .models import PaperPosition
from .service import (PaperError, approve, cancel, close_all, close_position, ignore, open_exposures, process_positions,
                      propose, propose_from_scan, reject, set_automation)
from .tasks import process_positions_task

UTC = timezone.utc
APPROVED = datetime(2026, 1, 14, 8, 5, tzinfo=UTC)


def candle(hour, o, h, l, c, day=14):
    return CandleData(datetime(2026, 1, day, hour, tzinfo=UTC), o, h, l, c, 1.0)


def run(candles, side="long", stop=98.0, target=104.0, units=1000.0, spread=0.0, now=None, max_candles=24):
    return simulate_position(symbol="AAA", market="stocks", side=side, stop=stop, target=target, units=units,
                             approved_at=APPROVED, candles=candles, now=now or APPROVED + timedelta(hours=6),
                             spread_pct=spread, max_candles=max_candles)


class EngineTests(SimpleTestCase):
    def test_fill_at_the_next_open_then_target(self):
        r = run([candle(9, 100, 101, 99.5, 100.5), candle(10, 100.5, 104.5, 100, 104)])
        self.assertEqual((r["state"], r["exit_reason"], r["exit_price"], r["bars_held"]), ("closed", "target", 104, 2))
        self.assertEqual(r["fill_time"], datetime(2026, 1, 14, 9, tzinfo=UTC))
        self.assertAlmostEqual(r["pnl"], 4000.0)
        self.assertAlmostEqual(r["r_multiple"], 2.0)
        self.assertAlmostEqual(r["spread_cost"], 0.0)

    def test_a_candle_touching_both_levels_is_a_stop(self):
        r = run([candle(9, 100, 104.2, 97.9, 101)])
        self.assertEqual((r["exit_reason"], r["exit_price"]), ("stop", 98.0))
        self.assertAlmostEqual(r["r_multiple"], -1.0)

    def test_gaps_fill_at_the_open(self):
        down = run([candle(9, 100, 101, 99.5, 100.5), candle(10, 97, 97.5, 96, 96.5)])
        self.assertEqual((down["exit_reason"], down["exit_price"]), ("stop", 97))
        self.assertAlmostEqual(down["r_multiple"], -1.5)
        up = run([candle(9, 100, 101, 99.5, 100.5), candle(10, 105, 106, 104.5, 105.5)])
        self.assertEqual((up["exit_reason"], up["exit_price"]), ("target", 105))
        self.assertAlmostEqual(up["pnl"], 5000.0)

    def test_time_exit_at_the_close_of_the_last_candle(self):
        candles = [candle(9, 100, 101, 99, 100), candle(10, 100, 101, 99, 100), candle(11, 100, 101, 99, 101)]
        r = run(candles, max_candles=3)
        self.assertEqual((r["exit_reason"], r["exit_price"], r["bars_held"]), ("timeout", 101, 3))
        self.assertEqual(r["exit_time"], datetime(2026, 1, 14, 12, tzinfo=UTC))
        self.assertAlmostEqual(r["r_multiple"], 0.5)

    def test_still_open_while_more_candles_are_needed(self):
        r = run([candle(9, 100, 101, 99, 100), candle(10, 100, 101, 99, 100)])
        self.assertEqual((r["state"], r["bars_held"], r["fill_price"]), ("open", 2, 100))

    def test_orders_wait_and_then_expire(self):
        old = [candle(7, 100, 101, 99, 100)]  # opened before the approval
        self.assertEqual(run(old, now=APPROVED + timedelta(hours=1))["state"], "waiting")
        self.assertEqual(run(old, now=APPROVED + timedelta(hours=4))["state"], "expired")
        late = run([candle(14, 100, 101, 99, 100)])  # the first candle after approval opens 5 hours later
        self.assertEqual(late["state"], "expired")

    def test_a_price_outside_the_plan_cancels_the_order(self):
        self.assertEqual(run([candle(9, 105, 106, 104.5, 105)])["state"], "cancelled")
        self.assertEqual(run([candle(9, 97, 98, 96, 97)])["state"], "cancelled")
        self.assertEqual(run([candle(9, 96, 97, 95, 96)], side="short", stop=102.0, target=96.0)["state"], "cancelled")

    def test_the_spread_is_paid_at_entry(self):
        long = run([candle(9, 100, 101, 99.5, 100.5), candle(10, 100.5, 104.5, 100, 104)], spread=0.5)
        self.assertAlmostEqual(long["fill_price"], 100.5)
        self.assertAlmostEqual(long["pnl"], 3500.0)
        self.assertAlmostEqual(long["spread_cost"], 500.0)
        self.assertAlmostEqual(long["r_multiple"], 1.4)
        short = run([candle(9, 100, 100.5, 95.8, 96)], side="short", stop=102.0, target=96.0, spread=0.5)
        self.assertAlmostEqual(short["fill_price"], 99.5)
        self.assertAlmostEqual(short["pnl"], 3500.0)
        self.assertAlmostEqual(short["r_multiple"], 1.4)

    def test_short_positions(self):
        r = run([candle(9, 100, 100.5, 95.8, 96)], side="short", stop=102.0, target=96.0)
        self.assertEqual((r["exit_reason"], r["exit_price"]), ("target", 96.0))
        self.assertAlmostEqual(r["pnl"], 4000.0)
        self.assertAlmostEqual(r["r_multiple"], 2.0)

    def test_profit_conversions(self):
        self.assertAlmostEqual(pnl_usd("EURUSD", "forex", "long", 10000, 1.0850, 1.0870), 20.0)
        self.assertAlmostEqual(pnl_usd("USDJPY", "forex", "long", 10000, 150.0, 151.0), 10000 / 151.0)
        self.assertAlmostEqual(pnl_usd("EURUSD", "forex", "short", 10000, 1.0850, 1.0870), -20.0)
        with self.assertRaises(CalculationError):
            pnl_usd("GBPJPY", "forex", "long", 1000, 190.0, 191.0)

    def test_the_simulation_is_repeatable(self):
        candles = [candle(9, 100, 101, 99.5, 100.5), candle(10, 100.5, 104.5, 100, 104)]
        self.assertEqual(run(candles), run(candles))


NOW = datetime(2026, 1, 14, 8, 5, tzinfo=UTC)
SIGNAL = "2026-01-14T07:00:00+00:00"


def make_user(name="tester"):
    return get_user_model().objects.create_user(name, f"{name}@example.com", "a-long-test-password-1")


def make_decision(user, symbol="EURUSD", market="forex", action="BUY", entry=1.0850, stop=1.0820, target=1.0910,
                  evidence=0.8, last_candle=SIGNAL, plan=True):
    instrument = Instrument.objects.get_or_create(symbol=symbol, defaults={"name": symbol, "market": market})[0]
    trade_plan = {"entry": entry, "stop_loss": stop, "take_profit": target, "risk_reward": 2.0} if plan else None
    return Decision.objects.create(
        user=user, instrument=instrument, trade_timeframe="1h", action=action, evidence_score=evidence,
        payload={"action": action, "instrument": symbol, "market": market, "trade_plan": trade_plan,
                 "data": {"last_candle": last_candle}, "explanation": f"{action} setup on {symbol}"})


def eur_candles(second):
    return [candle(7, 1.0850, 1.0852, 1.0845, 1.0850), candle(9, 1.0850, 1.0860, 1.0840, 1.0855), second]


TARGET_HIT = candle(10, 1.0855, 1.0915, 1.0850, 1.0910)
STOP_HIT = candle(10, 1.0855, 1.0858, 1.0815, 1.0816)


class ServiceTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def working(self, decision=None):
        position = propose(self.user, decision or make_decision(self.user), now=NOW)
        return approve(self.user, position.id, now=NOW)

    def test_a_proposal_waits_for_approval(self):
        position = propose(self.user, make_decision(self.user), now=NOW)
        self.assertEqual((position.status, position.source, position.side), ("pending", "manual", "long"))
        self.assertEqual(position.lots, 0.16)
        self.assertAlmostEqual(position.units, 16000.0, places=0)
        self.assertAlmostEqual(position.planned_risk, 48.0, places=1)
        self.assertEqual(position.pending_until, NOW + timedelta(hours=4))
        self.assertEqual(position.signal_candle, datetime(2026, 1, 14, 7, tzinfo=UTC))
        self.assertAlmostEqual(position.spread_pct, 0.01)
        self.assertEqual(Notification.objects.filter(user=self.user, kind="position").count(), 1)

    def test_bad_proposals_are_refused(self):
        with self.assertRaisesMessage(PaperError, "Only BUY or SELL"):
            propose(self.user, make_decision(self.user, action="HOLD", plan=False))
        with self.assertRaisesMessage(PaperError, "Only BUY or SELL"):
            propose(self.user, make_decision(self.user, last_candle=""))
        with self.assertRaisesMessage(PaperError, "belongs to another user"):
            propose(self.user, make_decision(make_user("other")))
        propose(self.user, make_decision(self.user), now=NOW)
        with self.assertRaisesMessage(PaperError, "already have"):
            propose(self.user, make_decision(self.user), now=NOW)
        engage_kill_switch(self.user, "test")
        with self.assertRaisesMessage(PaperError, "risk engine"):
            propose(self.user, make_decision(self.user, symbol="GBPUSD", entry=1.27, stop=1.267, target=1.276))

    def test_approval_rechecks_risk_and_allows_a_smaller_size(self):
        position = propose(self.user, make_decision(self.user), now=NOW)
        for bad in (0, 1.5, "half", True):
            with self.assertRaisesMessage(PaperError, "between 0 and 1"):
                approve(self.user, position.id, size_scale=bad, now=NOW)
        approved = approve(self.user, position.id, size_scale=0.5, now=NOW + timedelta(hours=1))
        self.assertEqual((approved.status, approved.lots), ("working", 0.08))
        self.assertAlmostEqual(approved.units, 8000.0, places=0)
        self.assertAlmostEqual(approved.planned_risk, 24.0, places=1)
        self.assertEqual(approved.approved_at, NOW + timedelta(hours=1))

    def test_late_and_unsafe_approvals_are_refused(self):
        late = propose(self.user, make_decision(self.user), now=NOW)
        with self.assertRaisesMessage(PaperError, "expired"):
            approve(self.user, late.id, now=NOW + timedelta(hours=5))
        late.refresh_from_db()
        self.assertEqual(late.status, "expired")

        other = propose(self.user, make_decision(self.user, symbol="GBPUSD", entry=1.27, stop=1.267, target=1.276), now=NOW)
        engage_kill_switch(self.user, "test")
        with self.assertRaisesMessage(PaperError, "risk engine"):
            approve(self.user, other.id, now=NOW)

    def test_reject_ignore_and_cancel(self):
        a = propose(self.user, make_decision(self.user), now=NOW)
        self.assertEqual(reject(self.user, a.id).status, "rejected")
        b = propose(self.user, make_decision(self.user), now=NOW)
        self.assertEqual(ignore(self.user, b.id).status, "ignored")
        c = self.working(make_decision(self.user, symbol="GBPUSD", entry=1.27, stop=1.267, target=1.276))
        self.assertEqual(cancel(self.user, c.id).status, "cancelled")
        with self.assertRaisesMessage(PaperError, "not available"):
            cancel(self.user, c.id)
        with self.assertRaises(LookupError):
            reject(make_user("other"), a.id)

    def test_a_target_closes_the_position_and_updates_everything(self):
        position = self.working()
        summary = process_positions(candle_source=lambda i: eur_candles(TARGET_HIT), now=NOW + timedelta(hours=3))
        position.refresh_from_db()
        self.assertEqual(summary["closed"], 1)
        self.assertEqual((position.status, position.exit_reason, position.bars_held), ("closed", "target", 2))
        self.assertAlmostEqual(position.fill_price, 1.0850 * 1.0001, places=6)
        self.assertAlmostEqual(position.pnl, 94.264, places=2)
        self.assertAlmostEqual(position.r_multiple, 1.8953, places=3)

        account = get_account(self.user)
        self.assertAlmostEqual(account.equity, 10094.264, places=2)
        self.assertEqual(account.consecutive_losses, 0)
        entry = JournalEntry.objects.get()
        self.assertEqual((entry.exit_reason, entry.ai_action, entry.entry_reason), ("target", "BUY", "BUY setup on EURUSD"))
        self.assertTrue(Notification.objects.filter(user=self.user, title__startswith="Take-profit reached").exists())

        again = process_positions(candle_source=lambda i: eur_candles(TARGET_HIT), now=NOW + timedelta(hours=4))
        self.assertEqual(again["closed"], 0)  # processing is repeatable and does not double count
        self.assertEqual(JournalEntry.objects.count(), 1)

    def test_a_stop_records_a_loss_and_a_streak(self):
        position = self.working()
        process_positions(candle_source=lambda i: eur_candles(STOP_HIT), now=NOW + timedelta(hours=3))
        position.refresh_from_db()
        self.assertEqual((position.status, position.exit_reason), ("closed", "stop"))
        self.assertAlmostEqual(position.pnl, 16000 * (1.0820 - 1.0851085), places=2)
        self.assertAlmostEqual(position.r_multiple, -1.0, places=3)
        account = get_account(self.user)
        self.assertEqual(account.consecutive_losses, 1)
        self.assertLess(account.equity, 10000)
        note = Notification.objects.get(title__startswith="Stop-loss triggered")
        self.assertEqual(note.severity, "warning")

    def test_orders_open_and_stale_things_expire(self):
        update_limits(self.user, {"max_correlated": 3})  # the default conservative profile allows only one USD-short position
        position = self.working()
        quiet = [candle(9, 1.0850, 1.0860, 1.0840, 1.0855), candle(10, 1.0855, 1.0860, 1.0845, 1.0850)]
        summary = process_positions(candle_source=lambda i: quiet, now=NOW + timedelta(hours=3))
        position.refresh_from_db()
        self.assertEqual((summary["opened"], position.status, position.bars_held), (1, "open", 2))
        self.assertTrue(Notification.objects.filter(title__startswith="Paper position opened").exists())

        stale = propose(self.user, make_decision(self.user, symbol="GBPUSD", entry=1.27, stop=1.267, target=1.276), now=NOW)
        process_positions(candle_source=lambda i: quiet, now=NOW + timedelta(hours=5))
        stale.refresh_from_db()
        self.assertEqual((stale.status, stale.reason), ("expired", "The proposal was not approved in time."))

        no_data = self.working(make_decision(self.user, symbol="USDCAD", entry=1.35, stop=1.347, target=1.356))
        process_positions(candle_source=lambda i: [], now=NOW + timedelta(hours=4))
        no_data.refresh_from_db()
        self.assertEqual(no_data.status, "expired")

    def test_the_emergency_stop_cancels_unfilled_orders_only(self):
        working = self.working()
        opened = PaperPosition.objects.create(
            user=self.user, instrument=make_decision(self.user, symbol="GBPUSD").instrument, side="long",
            status="open", planned_entry=1.27, stop_loss=1.267, take_profit=1.276, units=1000.0, planned_risk=3.0,
            signal_candle=NOW, approved_at=NOW, spread_pct=0.01)
        engage_kill_switch(self.user, "test")
        flat = [candle(9, 1.27, 1.271, 1.269, 1.27), candle(10, 1.27, 1.271, 1.269, 1.27)]
        process_positions(candle_source=lambda i: flat, now=NOW + timedelta(hours=3))
        working.refresh_from_db()
        opened.refresh_from_db()
        self.assertEqual(working.status, "cancelled")
        self.assertEqual(opened.status, "open")  # open positions keep managing themselves

    def test_manual_close_and_close_all(self):
        opened = PaperPosition.objects.create(
            user=self.user, instrument=make_decision(self.user).instrument, side="long", status="open",
            planned_entry=1.0850, stop_loss=1.0820, take_profit=1.0910, units=16000.0, planned_risk=48.0,
            signal_candle=NOW, approved_at=NOW, spread_pct=0.01, fill_time=NOW, fill_price=1.0851, open_price=1.0850)
        latest = [candle(9, 1.0850, 1.0870, 1.0840, 1.0865)]
        closed = close_position(self.user, opened.id, candle_source=lambda i: latest, now=NOW)
        self.assertEqual((closed.status, closed.exit_reason, closed.exit_price), ("closed", "manual", 1.0865))
        self.assertAlmostEqual(closed.pnl, 16000 * (1.0865 - 1.0851), places=2)

        pending = propose(self.user, make_decision(self.user, symbol="GBPUSD", entry=1.27, stop=1.267, target=1.276), now=NOW)
        counts = close_all(self.user, candle_source=lambda i: latest, now=NOW)
        pending.refresh_from_db()
        self.assertEqual((counts["cancelled"], pending.status), (1, "cancelled"))

    def test_automation_is_off_by_default_and_only_affects_scan_signals(self):
        update_limits(self.user, {"max_correlated": 3})  # the default conservative profile allows only one USD-short position
        self.assertEqual(propose(self.user, make_decision(self.user), source="scan", now=NOW).status, "pending")
        PaperPosition.objects.all().delete()

        set_automation(self.user, True)
        auto = propose(self.user, make_decision(self.user), source="scan", now=NOW)
        self.assertEqual((auto.status, auto.approved_at), ("working", NOW))
        manual = propose(self.user, make_decision(self.user, symbol="GBPUSD", entry=1.27, stop=1.267, target=1.276),
                         source="manual", now=NOW)
        self.assertEqual(manual.status, "pending")  # your own proposals always wait for you

    def test_proposals_from_a_scan(self):
        run_ = ScanRun.objects.create(user=self.user, status="completed")
        strong = make_decision(self.user, evidence=0.8)
        weak = make_decision(self.user, symbol="GBPUSD", entry=1.27, stop=1.267, target=1.276, evidence=0.5)
        for decision in (strong, weak):
            ScanResult.objects.create(run=run_, instrument=decision.instrument, status="analysed", action="BUY",
                                      evidence_score=decision.evidence_score, decision=decision, prescreen_score=0.8)
        created = propose_from_scan(run_, now=NOW)
        self.assertEqual([p.instrument.symbol for p in created], ["EURUSD"])  # the weak one is skipped
        self.assertEqual(propose_from_scan(run_, now=NOW), [])                # and duplicates are ignored

    def test_paper_positions_feed_the_risk_engine(self):
        self.working()
        self.assertEqual([(e.symbol, e.side) for e in open_positions(self.user)], [("EURUSD", "long")])
        verdict = assess_decision({"action": "BUY", "instrument": "GBPUSD", "market": "forex",
                                   "trade_plan": {"entry": 1.27, "stop_loss": 1.267, "take_profit": 1.276,
                                                  "risk_reward": 2.0}}, self.user)
        self.assertEqual(verdict["status"], "rejected")       # both trades would be short USD
        self.assertIn("short USD", verdict["reasons"][0])
        self.assertEqual(_providers.count(open_exposures), 1)  # registered exactly once

    def test_beat_schedule_and_task(self):
        self.assertEqual(settings.CELERY_BEAT_SCHEDULE["process-paper"]["task"], "paper_trading.process_positions")
        with patch("paper_trading.tasks.process_positions", return_value={"closed": 2}):
            self.assertEqual(process_positions_task.apply().get(), {"closed": 2})


class ApiTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def post(self, url, data=None):
        return self.client.post(url, data or {}, content_type="application/json")

    def test_overview_and_login(self):
        self.assertEqual(self.client.get("/api/paper/").status_code, 403)
        self.client.force_login(self.user)
        body = self.client.get("/api/paper/").json()
        self.assertEqual((body["settings"]["automation_enabled"], body["pending"], body["open"]), (False, [], []))

    def test_propose_endpoint(self):
        self.client.force_login(self.user)
        decision = make_decision(self.user)
        created = self.post("/api/paper/propose/", {"decision_id": decision.id})
        self.assertEqual((created.status_code, created.json()["status"]), (201, "pending"))
        self.assertEqual(self.post("/api/paper/propose/", {"decision_id": decision.id}).status_code, 400)
        self.assertEqual(self.post("/api/paper/propose/", {"decision_id": 9999}).status_code, 404)
        foreign = make_decision(make_user("other"), symbol="GBPUSD")
        self.assertEqual(self.post("/api/paper/propose/", {"decision_id": foreign.id}).status_code, 404)

    def test_action_endpoints(self):
        self.client.force_login(self.user)
        position = propose(self.user, make_decision(self.user))
        self.assertEqual(self.post(f"/api/paper/{position.id}/approve/", {"size_scale": 2}).status_code, 400)
        approved = self.post(f"/api/paper/{position.id}/approve/", {"size_scale": 0.5})
        self.assertEqual((approved.status_code, approved.json()["status"], approved.json()["lots"]), (200, "working", 0.08))
        self.assertEqual(self.post(f"/api/paper/{position.id}/cancel/").json()["status"], "cancelled")
        self.assertEqual(self.post(f"/api/paper/{position.id}/cancel/").status_code, 400)

        other = propose(self.user, make_decision(self.user))
        self.assertEqual(self.post(f"/api/paper/{other.id}/reject/").json()["status"], "rejected")
        third = propose(self.user, make_decision(self.user))
        self.assertEqual(self.post(f"/api/paper/{third.id}/ignore/").json()["status"], "ignored")

        self.client.force_login(make_user("stranger"))
        self.assertEqual(self.post(f"/api/paper/{third.id}/reject/").status_code, 404)

    def test_automation_switch_and_close_all_confirmation(self):
        self.client.force_login(self.user)
        refused = self.client.put("/api/paper/settings/", {"automation_enabled": True}, content_type="application/json")
        self.assertEqual(refused.status_code, 400)  # turning it on needs the Trading Bots page (phrase and authenticator code)
        self.assertIn("Trading Bots", refused.json()["detail"])
        set_automation(self.user, True)
        off = self.client.put("/api/paper/settings/", {"automation_enabled": False}, content_type="application/json")
        self.assertFalse(off.json()["settings"]["automation_enabled"])
        bad = self.client.put("/api/paper/settings/", {"automation_enabled": "yes"}, content_type="application/json")
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self.post("/api/paper/close-all/").status_code, 400)
        self.assertEqual(self.post("/api/paper/close-all/", {"confirm": True}).status_code, 200)    

CATALOG = [("EURUSD", "Euro / US Dollar", "forex")]


@override_settings(CHATBOT={"RESPONDER": "rule"})
class ChatTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def say(self, text, conversation_id=None):
        return self.client.post("/api/chat/message/", {"text": text, "conversation_id": conversation_id},
                                content_type="application/json").json()["reply"]["content"]

    def test_parser(self):
        self.assertEqual(parse("Paper trade this", CATALOG).intent, "paper_trade")
        self.assertEqual(parse("Show my open positions", CATALOG).intent, "positions")
        for text in ("Show my journal", "What is my win rate?", "How am I doing?"):
            self.assertEqual(parse(text, CATALOG).intent, "journal_summary", text)
        self.assertEqual(parse("Review my trading strategy", CATALOG).intent, "review")
        self.assertEqual(parse("Position size for EURUSD balance 10000", CATALOG).intent, "position_size")

    def test_positions_and_journal_in_chat(self):
        self.assertIn("Nothing is pending", self.say("Show my positions"))
        self.assertIn("no closed paper trades yet", self.say("Show my journal"))

    def test_paper_trade_this_uses_the_last_decision(self):
        self.assertIn("Analyse an instrument first", self.say("Paper trade this"))
        decision = make_decision(self.user)
        conversation = Conversation.objects.create(user=self.user, title="t")
        Message.objects.create(conversation=conversation, role="assistant", content="x",
                               data={"kind": "analysis", "instrument": "EURUSD", "decision_id": decision.id})
        reply = self.say("Paper trade this", conversation.id)
        self.assertIn("Paper trade proposed: long EURUSD", reply)
        self.assertEqual(PaperPosition.objects.get().status, "pending")
        self.assertIn("already have", self.say("Paper trade this", conversation.id))