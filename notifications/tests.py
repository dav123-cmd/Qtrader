from django.test import TestCase

# Create your tests here.
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.utils import timezone

from central_intelligence.models import Decision
from market_data.models import Instrument
from market_scanner.models import ScanResult, ScanRun

from .channels import EmailChannel
from .models import Notification
from .rules import alert_scan_failed, generate_scan_alerts
from .service import get_preferences, notify


def make_user(name="tester"):
    return get_user_model().objects.create_user(name, f"{name}@example.com", "a-long-test-password-1")


def make_result(run, symbol, action, evidence, tags=None, status="analysed"):
    instrument = Instrument.objects.get_or_create(symbol=symbol, defaults={"name": symbol, "market": "forex"})[0]
    decision = None
    if status == "analysed":
        plan = ({"entry": 1.0, "stop_loss": 0.98, "take_profit": 1.04, "risk_reward": 2.0}
                if action in ("BUY", "SELL") else None)
        decision = Decision.objects.create(
            user=run.user, instrument=instrument, trade_timeframe="1h", action=action, evidence_score=evidence,
            payload={"report": {"headline": f"{action} {symbol} on 1h"}, "explanation": "x", "trade_plan": plan,
                     "data": {"last_candle": "2026-01-14T07:00:00+00:00"}})
    return ScanResult.objects.create(
        run=run, instrument=instrument, status=status, action=action if status == "analysed" else "",
        evidence_score=evidence, prescreen_score=0.8, bias="bullish", tags=tags or [], decision=decision,
        prescreen={"atr_pct": 0.4})


class ServiceTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def test_notify_creates_a_notification(self):
        n = notify(self.user, "system", "Hello", "Body", {"a": 1})
        self.assertEqual((n.title, n.body, n.data, n.read_at), ("Hello", "Body", {"a": 1}, None))
        self.assertEqual(Notification.objects.count(), 1)

    def test_cooldown_suppresses_duplicates_until_it_expires(self):
        first = notify(self.user, "opportunity", "A", dedupe_key="k", cooldown_hours=6)
        self.assertIsNotNone(first)
        self.assertIsNone(notify(self.user, "opportunity", "A", dedupe_key="k", cooldown_hours=6))
        Notification.objects.filter(pk=first.pk).update(created_at=timezone.now() - timedelta(hours=7))
        self.assertIsNotNone(notify(self.user, "opportunity", "A", dedupe_key="k", cooldown_hours=6))
        self.assertIsNotNone(notify(self.user, "opportunity", "A", dedupe_key="other", cooldown_hours=6))

    def test_muted_kinds_are_dropped(self):
        prefs = get_preferences(self.user)
        prefs.muted_kinds = ["volatility"]
        prefs.save()
        self.assertIsNone(notify(self.user, "volatility", "Spike"))
        self.assertIsNotNone(notify(self.user, "opportunity", "Setup"))

    def test_no_user_means_no_notification(self):
        self.assertIsNone(notify(None, "system", "Nobody"))

    def test_email_is_opt_in(self):
        notify(self.user, "system", "First")
        self.assertEqual(len(mail.outbox), 0)
        prefs = get_preferences(self.user)
        prefs.email_enabled = True
        prefs.save()
        notify(self.user, "system", "Second")
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(mail.outbox[0].subject.startswith("[QuantumTrader X]"))

    def test_a_failing_channel_never_loses_the_notification(self):
        prefs = get_preferences(self.user)
        prefs.email_enabled = True
        prefs.save()
        with patch.object(EmailChannel, "send", side_effect=RuntimeError("smtp down")):
            n = notify(self.user, "system", "Still saved")
        self.assertIsNotNone(n)
        self.assertEqual(Notification.objects.count(), 1)


class RuleTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def run_with(self, *specs, status="completed"):
        run = ScanRun.objects.create(user=self.user, status=status)
        for spec in specs:
            make_result(run, *spec[:3], **(spec[3] if len(spec) > 3 else {}))
        return run

    def test_opportunity_alerts_only_for_strong_buy_or_sell(self):
        run = self.run_with(("AAA", "BUY", 0.82), ("BBB", "SELL", 0.60), ("CCC", "HOLD", 0.90))
        created = generate_scan_alerts(run)
        self.assertEqual([n.kind for n in created], ["opportunity"])
        self.assertIn("BUY AAA", created[0].title)
        self.assertIn("Entry 1.0", created[0].body)
        self.assertEqual(created[0].data["link"], "/market-scanner/")

    def test_the_same_setup_is_not_alerted_again_within_the_cooldown(self):
        generate_scan_alerts(self.run_with(("AAA", "BUY", 0.82)))
        again = generate_scan_alerts(self.run_with(("AAA", "BUY", 0.83)))
        self.assertEqual(again, [])
        self.assertEqual(Notification.objects.filter(kind="opportunity").count(), 1)

    def test_signal_change_alerts(self):
        self.run_with(("AAA", "BUY", 0.8), ("BBB", "BUY", 0.8))
        run = self.run_with(("AAA", "HOLD", 0.5), ("BBB", "SELL", 0.4))
        notes = {n.data["symbol"]: n for n in generate_scan_alerts(run) if n.kind == "signal_change"}
        self.assertIn("no longer qualifies", notes["AAA"].title)
        self.assertEqual(notes["AAA"].severity, "info")
        self.assertIn("reversed", notes["BBB"].title)
        self.assertEqual(notes["BBB"].severity, "warning")

    def test_volatility_alerts_from_scan_tags(self):
        run = self.run_with(("AAA", "", 0.5, {"status": "screened", "tags": ["volatility_spike"]}),
                            ("BBB", "", 0.5, {"status": "screened", "tags": ["anomaly"]}),
                            ("CCC", "", 0.5, {"status": "screened", "tags": ["momentum"]}))
        notes = {n.data["symbol"]: n for n in generate_scan_alerts(run)}
        self.assertEqual(set(notes), {"AAA", "BBB"})
        self.assertEqual((notes["AAA"].severity, notes["BBB"].severity), ("info", "warning"))

    def test_failed_runs_and_ownerless_runs(self):
        failed = ScanRun.objects.create(user=self.user, status="failed", error="boom")
        self.assertEqual(generate_scan_alerts(failed), [])
        note = alert_scan_failed(failed)
        self.assertEqual((note.kind, note.severity), ("scan", "critical"))
        ownerless = ScanRun.objects.create(user=None, status="completed")
        self.assertEqual(generate_scan_alerts(ownerless), [])


class ApiTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def test_requires_login(self):
        self.client.logout()
        self.assertEqual(self.client.get("/api/notifications/").status_code, 403)

    def test_list_unread_and_mark_read(self):
        a = notify(self.user, "system", "One")
        notify(self.user, "system", "Two")
        notify(make_user("other"), "system", "Not mine")
        body = self.client.get("/api/notifications/").json()
        self.assertEqual((body["unread_count"], len(body["notifications"])), (2, 2))

        self.assertEqual(self.client.post(f"/api/notifications/{a.id}/read/").status_code, 200)
        body = self.client.get("/api/notifications/?unread=1").json()
        self.assertEqual((body["unread_count"], [n["title"] for n in body["notifications"]]), (1, ["Two"]))

        self.assertEqual(self.client.post("/api/notifications/read-all/").json()["marked"], 1)
        self.assertEqual(self.client.get("/api/notifications/").json()["unread_count"], 0)

    def test_marking_someone_elses_notification_is_a_404(self):
        theirs = notify(make_user("other"), "system", "Private")
        self.assertEqual(self.client.post(f"/api/notifications/{theirs.id}/read/").status_code, 404)

    def test_preferences_round_trip_and_validation(self):
        body = self.client.get("/api/notifications/preferences/").json()
        self.assertEqual((body["muted_kinds"], body["email_enabled"]), ([], False))
        self.assertIn("opportunity", body["kinds"])

        ok = self.client.put("/api/notifications/preferences/", {"muted_kinds": ["volatility"], "email_enabled": True},
                             content_type="application/json")
        self.assertEqual(ok.json()["muted_kinds"], ["volatility"])
        self.assertTrue(get_preferences(self.user).email_enabled)

        for bad in ({"muted_kinds": ["nonsense"]}, {"muted_kinds": "volatility"}, {"email_enabled": "yes"}):
            self.assertEqual(self.client.put("/api/notifications/preferences/", bad,
                                             content_type="application/json").status_code, 400)