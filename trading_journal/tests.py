from datetime import datetime, timedelta, timezone

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone as dj_timezone

from market_data.models import Instrument
from paper_trading.models import PaperPosition

from .models import JournalEntry
from .service import record_closed_position, summary


def make_user(name="tester"):
    return get_user_model().objects.create_user(name, f"{name}@example.com", "a-long-test-password-1")


def entry(user, symbol, market, pnl, r, reason="target", bars=5, spread=1.0):
    instrument = Instrument.objects.get_or_create(symbol=symbol, defaults={"name": symbol, "market": market})[0]
    position = PaperPosition.objects.create(
        user=user, instrument=instrument, side="long", status="closed", planned_entry=1.0, stop_loss=0.9,
        take_profit=1.2, units=1.0, planned_risk=1.0, signal_candle=datetime(2026, 1, 1, tzinfo=timezone.utc),
        exit_reason=reason, pnl=pnl, r_multiple=r, bars_held=bars, spread_cost=spread)
    return record_closed_position(position)


class JournalTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def test_recording_is_idempotent_and_keeps_the_trade_as_it_was(self):
        first = entry(self.user, "EURUSD", "forex", 50.0, 1.0)
        again = record_closed_position(first.position)
        self.assertEqual(first.pk, again.pk)
        self.assertEqual((first.symbol, first.pnl, first.exit_reason, first.ai_action), ("EURUSD", 50.0, "target", "BUY"))

    def test_summary_statistics_and_periods(self):
        entry(self.user, "EURUSD", "forex", 100.0, 2.0, "target")
        entry(self.user, "GBPUSD", "forex", -50.0, -1.0, "stop")
        old = entry(self.user, "BTCUSD", "crypto", -50.0, -1.0, "stop", bars=9)
        JournalEntry.objects.filter(pk=old.pk).update(created_at=dj_timezone.now() - timedelta(days=20))

        s = summary(self.user, "all")
        self.assertEqual((s["trades"], s["winners"]), (3, 1))
        self.assertAlmostEqual(s["hit_rate"], 1 / 3)
        self.assertAlmostEqual(s["total_pnl"], 0.0)
        self.assertAlmostEqual(s["mean_r"], 0.0)
        self.assertEqual((s["best"], s["worst"]), (100.0, -50.0))
        self.assertAlmostEqual(s["avg_bars"], 19 / 3)
        self.assertEqual(s["by_exit_reason"], {"target": 1, "stop": 2})
        self.assertEqual(s["by_market"]["forex"]["trades"], 2)
        self.assertAlmostEqual(s["by_market"]["crypto"]["pnl"], -50.0)

        self.assertEqual(summary(self.user, "week")["trades"], 2)
        self.assertEqual(summary(self.user, "month")["trades"], 3)
        self.assertEqual(summary(make_user("other"), "all"), {"period": "all", "trades": 0})

    def test_api_lists_entries_and_saves_notes_for_the_owner_only(self):
        mine = entry(self.user, "EURUSD", "forex", 50.0, 1.0)
        self.assertEqual(self.client.get("/api/journal/").status_code, 403)
        self.client.force_login(self.user)
        body = self.client.get("/api/journal/?period=all").json()
        self.assertEqual((body["summary"]["trades"], body["entries"][0]["symbol"]), (1, "EURUSD"))
        self.assertEqual(self.client.get("/api/journal/?period=year").status_code, 400)

        saved = self.client.put(f"/api/journal/{mine.id}/notes/", {"notes": "Good patience."}, content_type="application/json")
        self.assertEqual(saved.json()["notes"], "Good patience.")
        too_long = self.client.put(f"/api/journal/{mine.id}/notes/", {"notes": "x" * 1001}, content_type="application/json")
        self.assertEqual(too_long.status_code, 400)

        self.client.force_login(make_user("stranger"))
        self.assertEqual(self.client.put(f"/api/journal/{mine.id}/notes/", {"notes": "hi"},
                                         content_type="application/json").status_code, 404)