from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from central_intelligence.models import Decision
from market_data.models import Instrument
from market_data.providers.base import ProviderError
from market_data.types import CandleData
from notifications.models import Notification

from .models import ScanResult, ScanRun, SignalOutcome
from .scan import run_scan
from .signals import evaluate_signal, forward_stats, register_signals, track_signals
from .tasks import track_signals_task
from .tests import make_instruments, make_screener

UTC = timezone.utc
SIGNAL_CANDLE = "2026-01-14T07:00:00+00:00"
BUY_PLAN = {"entry": 100.0, "stop_loss": 98.0, "take_profit": 104.0, "risk_reward": 2.0}
SELL_PLAN = {"entry": 100.0, "stop_loss": 102.0, "take_profit": 96.0, "risk_reward": 2.0}


def candle(hour_offset, high, low, close=None):
    ts = datetime(2026, 1, 14, 7, tzinfo=UTC) + timedelta(hours=hour_offset)
    mid = (high + low) / 2
    return CandleData(ts, mid, high, low, mid if close is None else close, 1.0)


class SignalEvaluationTests(SimpleTestCase):
    def test_long_target_hit(self):
        result = evaluate_signal("BUY", BUY_PLAN, [candle(1, 101, 99.5), candle(2, 104.2, 100)], horizon=24)
        self.assertEqual((result["status"], result["r"], result["exit"], result["checked"]), ("target_hit", 2.0, 104.0, 2))

    def test_stop_hit_and_both_barriers_in_one_candle_counts_as_a_stop(self):
        self.assertEqual(evaluate_signal("BUY", BUY_PLAN, [candle(1, 100.5, 97.9)], 24)["status"], "stop_hit")
        both = evaluate_signal("BUY", BUY_PLAN, [candle(1, 105, 97)], 24)
        self.assertEqual((both["status"], both["r"]), ("stop_hit", -1.0))

    def test_short_is_the_mirror_image(self):
        self.assertEqual(evaluate_signal("SELL", SELL_PLAN, [candle(1, 100.5, 95.9)], 24)["status"], "target_hit")
        self.assertEqual(evaluate_signal("SELL", SELL_PLAN, [candle(1, 102.1, 99)], 24)["status"], "stop_hit")

    def test_a_signal_expires_after_the_horizon_with_a_partial_result(self):
        candles = [candle(i, 101.5, 99.5, close=101) for i in range(1, 4)]
        result = evaluate_signal("BUY", BUY_PLAN, candles, horizon=3)
        self.assertEqual((result["status"], result["checked"]), ("expired", 3))
        self.assertAlmostEqual(result["r"], 0.5)  # (101 - 100) / 2

    def test_a_signal_stays_open_until_the_horizon(self):
        result = evaluate_signal("BUY", BUY_PLAN, [candle(1, 101.5, 99.5), candle(2, 101.5, 99.5)], horizon=3)
        self.assertEqual((result["status"], result["checked"]), ("open", 2))


def make_signal(user, symbol="AAA", action="BUY", plan=None, last_candle=SIGNAL_CANDLE, with_run=False):
    instrument = Instrument.objects.get_or_create(symbol=symbol, defaults={"name": symbol, "market": "forex"})[0]
    decision = Decision.objects.create(
        user=user, instrument=instrument, trade_timeframe="1h", action=action, evidence_score=0.8,
        payload={"trade_plan": plan or BUY_PLAN, "data": {"last_candle": last_candle},
                 "report": {"headline": f"{action} {symbol} on 1h"}, "explanation": "x"})
    return decision


class SignalTrackingTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("tester", "tester@example.com", "a-long-test-password-1")

    def test_register_signals_only_tracks_buy_and_sell_with_a_plan(self):
        run = ScanRun.objects.create(user=self.user, status="completed")
        (a, b, c) = make_instruments("AAA", "BBB", "CCC")
        buy = make_signal(self.user, "AAA", "BUY")
        hold = Decision.objects.create(user=self.user, instrument=b, trade_timeframe="1h", action="HOLD", payload={})
        no_plan = Decision.objects.create(user=self.user, instrument=c, trade_timeframe="1h", action="BUY",
                                          payload={"trade_plan": None})
        for instrument, decision, action in ((a, buy, "BUY"), (b, hold, "HOLD"), (c, no_plan, "BUY")):
            ScanResult.objects.create(run=run, instrument=instrument, status="analysed", action=action,
                                      decision=decision, prescreen_score=0.8)
        created = register_signals(run)
        self.assertEqual([o.decision_id for o in created], [buy.id])
        self.assertEqual(register_signals(run), [])  # registering twice creates nothing new

    def test_tracking_resolves_a_signal_and_sends_an_alert(self):
        decision = make_signal(self.user)
        SignalOutcome.objects.create(decision=decision)
        candles = [candle(-1, 100, 99), candle(0, 100.2, 99.8), candle(1, 101, 99.5), candle(2, 104.5, 100)]
        resolved = track_signals(candle_source=lambda instrument: candles)

        self.assertEqual(len(resolved), 1)
        outcome = SignalOutcome.objects.get()
        self.assertEqual((outcome.status, outcome.r_multiple, outcome.candles_checked), ("target_hit", 2.0, 2))
        note = Notification.objects.get(user=self.user)
        self.assertEqual(note.kind, "signal_outcome")
        self.assertIn("Take-profit reached", note.title)
        self.assertIn("not a position", note.body)

    def test_a_history_gap_makes_a_signal_unresolvable(self):
        SignalOutcome.objects.create(decision=make_signal(self.user))
        late = [candle(10, 101, 99), candle(11, 101, 99)]
        self.assertEqual(track_signals(candle_source=lambda instrument: late), [])
        outcome = SignalOutcome.objects.get()
        self.assertEqual(outcome.status, "unresolvable")
        self.assertEqual(Notification.objects.count(), 0)

    def test_provider_errors_leave_the_signal_open(self):
        SignalOutcome.objects.create(decision=make_signal(self.user))

        def broken(instrument):
            raise ProviderError("down")

        self.assertEqual(track_signals(candle_source=broken), [])
        outcome = SignalOutcome.objects.get()
        self.assertEqual(outcome.status, "open")
        self.assertIsNotNone(outcome.last_checked_at)

    def test_forward_stats(self):
        for status, r in (("target_hit", 2.0), ("target_hit", 2.0), ("stop_hit", -1.0), ("stop_hit", -1.0),
                          ("stop_hit", -1.0), ("expired", 0.3), ("open", None)):
            decision = make_signal(self.user, symbol=f"S{SignalOutcome.objects.count()}")
            SignalOutcome.objects.create(decision=decision, status=status, r_multiple=r)
        stats = forward_stats()
        self.assertEqual((stats["resolved"], stats["open"], stats["target_hits"], stats["stop_hits"], stats["expired"]),
                         (6, 1, 2, 3, 1))
        self.assertAlmostEqual(stats["hit_rate"], 2 / 6)
        self.assertAlmostEqual(stats["mean_r"], 1.3 / 6)
        self.assertAlmostEqual(stats["total_r"], 1.3)

    def test_signals_api(self):
        self.client.force_login(self.user)
        SignalOutcome.objects.create(decision=make_signal(self.user), status="stop_hit", r_multiple=-1.0)
        body = self.client.get("/api/scanner/signals/").json()
        self.assertEqual(body["stats"]["stop_hits"], 1)
        row = body["signals"][0]
        self.assertEqual((row["symbol"], row["action"], row["status"], row["r_multiple"]), ("AAA", "BUY", "stop_hit", -1.0))
        self.assertEqual(row["plan"]["entry"], 100.0)
        self.client.logout()
        self.assertEqual(self.client.get("/api/scanner/signals/").status_code, 403)


def strong_buy_analyser(instrument, timeframe, user):
    decision = make_signal(user, instrument.symbol, "BUY")
    return {"id": decision.id, "action": "BUY", "evidence": {"score": 0.8}}


class IntegrationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("owner", "owner@example.com", "a-long-test-password-1")
        make_instruments("AAA")

    def test_a_completed_scan_registers_signals_and_raises_alerts(self):
        run_scan(user=self.user, screener=make_screener({"AAA": 0.9}), analyser=strong_buy_analyser, sleep=0)
        self.assertEqual(SignalOutcome.objects.filter(status="open").count(), 1)
        note = Notification.objects.get(user=self.user, kind="opportunity")
        self.assertIn("BUY AAA", note.title)

    def test_alert_failures_never_break_a_scan(self):
        with patch("market_scanner.scan.generate_scan_alerts", side_effect=RuntimeError("boom")):
            run = run_scan(user=self.user, screener=make_screener({"AAA": 0.9}), analyser=strong_buy_analyser, sleep=0)
        self.assertEqual(run.status, "completed")

    def test_scan_failure_raises_a_critical_alert(self):
        with patch("market_scanner.scan._analyse_top", side_effect=RuntimeError("worker exploded")):
            with self.assertRaises(RuntimeError):
                run_scan(user=self.user, screener=make_screener({"AAA": 0.9}), analyser=strong_buy_analyser, sleep=0)
        note = Notification.objects.get(kind="scan")
        self.assertEqual(note.severity, "critical")

    def test_beat_schedule_and_task(self):
        self.assertEqual(settings.CELERY_BEAT_SCHEDULE["track-signals"]["task"], "market_scanner.track_signals")
        with patch("market_scanner.tasks.track_signals", return_value=[SimpleNamespace()]):
            self.assertEqual(track_signals_task.apply().get(), {"resolved": 1})