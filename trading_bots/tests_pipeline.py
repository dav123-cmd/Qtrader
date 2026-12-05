import time
from datetime import datetime, timezone as dt_tz
from io import StringIO
from types import SimpleNamespace
from unittest import mock

from celery.schedules import crontab
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from central_intelligence.models import Decision
from market_data.models import Instrument
from market_scanner.models import ScanResult, ScanRun
from paper_trading import service as paper_service
from paper_trading.models import PaperSettings
from paper_trading.service import PaperError
from risk_management import service as risk_service
from risk_management.models import RiskAccount
from trading_bots import log, pipeline, rules
from trading_bots.models import BotDecisionLog

User = get_user_model()


def make_user(name="trader"):
    return User.objects.create_user(username=name, email=f"{name}@example.com", password="correct-horse-battery-1")


class PipelineTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_instruments", stdout=StringIO())
        cls.aapl = Instrument.objects.get(symbol="AAPL")

    def setUp(self):
        cache.clear()
        self.user = make_user()

    def make_scan(self, score=0.9, instrument=None):
        instrument = instrument or self.aapl
        run = ScanRun.objects.create(user=self.user, status="completed", finished_at=timezone.now())
        decision = Decision.objects.create(instrument=instrument, trade_timeframe="1h", action="BUY",
                                           evidence_score=score, payload={})
        result = ScanResult.objects.create(run=run, instrument=instrument, status="analysed", action="BUY",
                                           evidence_score=score, decision=decision)
        return run, result

    def run_scan(self, run, **propose_kwargs):
        with mock.patch.object(paper_service, "propose", **propose_kwargs):
            paper_service.propose_from_scan(run)

    def test_record_stores_the_decision(self):
        run, result = self.make_scan()
        log.record(run, result, "skipped", "because")
        row = BotDecisionLog.objects.get()
        self.assertEqual((row.symbol, row.action, row.outcome, row.reason, row.scan_run_id),
                         ("AAPL", "BUY", "skipped", "because", run.pk))

    def test_record_never_raises(self):
        run, result = self.make_scan()
        with mock.patch.object(BotDecisionLog.objects, "create", side_effect=RuntimeError("db down")):
            log.record(run, result, "skipped", "x")  # must not raise

    def test_scan_logs_weak_evidence_as_skipped(self):
        run, _ = self.make_scan(score=0.5)
        self.run_scan(run, return_value=SimpleNamespace(status="working"))
        row = BotDecisionLog.objects.get()
        self.assertEqual(row.outcome, "skipped")
        self.assertIn("evidence", row.reason)

    def test_scan_logs_a_bot_limit_skip(self):
        PaperSettings.objects.update_or_create(user=self.user, defaults={"automation_enabled": True})
        rules.update_rules(self.user, {"allowed_markets": ["crypto"]})
        run, _ = self.make_scan()
        self.run_scan(run, return_value=SimpleNamespace(status="working"))
        row = BotDecisionLog.objects.get()
        self.assertEqual(row.outcome, "skipped")
        self.assertIn("bot limit", row.reason)

    def test_scan_logs_an_order_when_the_position_is_working(self):
        run, _ = self.make_scan()
        self.run_scan(run, return_value=SimpleNamespace(status="working"))
        self.assertEqual(BotDecisionLog.objects.get().outcome, "order_placed")

    def test_scan_logs_a_proposal_when_the_position_is_pending(self):
        run, _ = self.make_scan()
        self.run_scan(run, return_value=SimpleNamespace(status="pending"))
        self.assertEqual(BotDecisionLog.objects.get().outcome, "proposal_created")

    def test_scan_logs_the_risk_engine_reason(self):
        run, _ = self.make_scan()
        self.run_scan(run, side_effect=PaperError("The risk engine rejected this trade: too many positions."))
        row = BotDecisionLog.objects.get()
        self.assertEqual(row.outcome, "skipped")
        self.assertIn("risk engine", row.reason)

    @override_settings(CELERY_BEAT_SCHEDULE={"hourly-scan": {"task": "x", "schedule": crontab(minute=5)}})
    def test_next_scan_time_follows_the_schedule(self):
        early = datetime(2026, 12, 4, 10, 3, tzinfo=dt_tz.utc)
        late = datetime(2026, 12, 4, 10, 7, tzinfo=dt_tz.utc)
        self.assertEqual(pipeline.next_scan_time(early), datetime(2026, 12, 4, 10, 5, tzinfo=dt_tz.utc))
        self.assertEqual(pipeline.next_scan_time(late), datetime(2026, 12, 4, 11, 5, tzinfo=dt_tz.utc))

    def test_scheduler_alive_depends_on_the_heartbeat(self):
        self.assertFalse(pipeline.pipeline_state(self.user)["scheduler"]["alive"])
        cache.set("worker_heartbeat", time.time())
        self.assertTrue(pipeline.pipeline_state(self.user)["scheduler"]["alive"])

    def test_last_scan_decisions_and_today_counts(self):
        run, _ = self.make_scan()
        outcomes = ("order_placed", "skipped", "proposal_created", "mirror_sent", "mirror_skipped",
                    "mirror_failed", "unrelated")
        for outcome in outcomes:
            BotDecisionLog.objects.create(user=self.user, scan_run_id=run.pk, symbol="AAPL", action="BUY",
                                          outcome=outcome)
        state = pipeline.pipeline_state(self.user)
        self.assertEqual(len(state["last_scan_decisions"]), len(outcomes))
        self.assertEqual(state["today"], {"candidates": 3, "orders": 1, "proposals": 1, "skipped": 1,
                                          "mirrored": 0, "mirror_issues": 0})
        self.assertEqual(state["last_scan"]["status"], "completed")

    def test_warnings_for_missing_scheduler_and_kill_switch(self):
        PaperSettings.objects.update_or_create(user=self.user, defaults={"automation_enabled": True})
        self.assertTrue(any("scheduler" in w for w in pipeline.pipeline_state(self.user)["warnings"]))
        risk_service.get_account(self.user)
        RiskAccount.objects.filter(user=self.user).update(kill_switch=True)
        self.assertTrue(any("kill switch" in w for w in pipeline.pipeline_state(self.user)["warnings"]))

    def test_api_state_includes_the_pipeline(self):
        self.client.force_login(self.user)
        data = self.client.get("/api/bots/").json()["pipeline"]
        for key in ("scheduler", "last_scan_decisions", "today", "warnings", "active_positions"):
            self.assertIn(key, data)