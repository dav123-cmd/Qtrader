import time
from datetime import timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from central_intelligence.models import Decision
from dashboard import overview_data, performance_data
from dashboard.performance_data import flat_metrics, r_stats
from backtesting.models import BacktestRun
from market_data.models import Instrument
from market_scanner.models import SignalOutcome
from paper_trading.models import PaperPosition
from prediction_engine.models import ModelCheck, ModelVersion
from risk_management import service as risk_service
from risk_management.models import RiskAccount
from trade_execution.models import BrokerConnection
from trading_journal.models import JournalEntry
from trading_strategies.models import StrategyVersion

User = get_user_model()


def make_user(name="trader"):
    return User.objects.create_user(username=name, email=f"{name}@example.com", password="correct-horse-battery-1")


def make_position(user, instrument, status="open", source="manual", **kw):
    base = dict(user=user, instrument=instrument, side="long", status=status, source=source, planned_entry=100.0,
                stop_loss=98.0, take_profit=104.0, units=10.0, planned_risk=20.0, signal_candle=timezone.now())
    base.update(kw)
    return PaperPosition.objects.create(**base)


def make_entry(user, instrument, pnl, r, source="scan", exit_time=None):
    position = make_position(user, instrument, status="closed", source=source)
    return JournalEntry.objects.create(
        user=user, position=position, symbol=instrument.symbol, market="stocks", side="long", source=source,
        ai_action="BUY", exit_reason="target", stop_loss=98.0, take_profit=104.0, units=10.0, pnl=pnl,
        r_multiple=r, exit_time=exit_time or timezone.now())


def make_decision(instrument, score=0.8):
    return Decision.objects.create(instrument=instrument, trade_timeframe="1h", action="BUY",
                                   evidence_score=score, payload={})


class SeededCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_instruments", stdout=StringIO())
        cls.aapl = Instrument.objects.get(symbol="AAPL")

    def setUp(self):
        cache.clear()
        self.user = make_user()


class OverviewDataTests(SeededCase):
    def test_internal_account_day_change_and_drawdown(self):
        now = timezone.now()
        risk_service.get_account(self.user, now)
        RiskAccount.objects.filter(user=self.user).update(equity=10250.0, day_start_equity=10000.0, peak_equity=10300.0)
        data = overview_data.internal_account(self.user, now)
        self.assertEqual(data["equity"], 10250.0)
        self.assertEqual(data["day_change"], 250.0)
        self.assertAlmostEqual(data["day_change_pct"], 2.5)
        self.assertAlmostEqual(data["drawdown_pct"], 50 / 10300 * 100)

    def test_position_counts_by_status(self):
        for status in ("open", "open", "working", "pending", "closed"):
            make_position(self.user, self.aapl, status=status)
        data = overview_data.internal_account(self.user, timezone.now())
        self.assertEqual((data["open_positions"], data["working"], data["pending_approval"]), (2, 1, 1))

    def test_realized_today_ignores_older_entries(self):
        now = timezone.now()
        make_entry(self.user, self.aapl, 30.0, 1.0, exit_time=now)
        make_entry(self.user, self.aapl, 50.0, 2.0, exit_time=now - timedelta(days=3))
        self.assertEqual(overview_data.internal_account(self.user, now)["realized_today"], 30.0)

    def test_alpaca_not_connected(self):
        data = overview_data.alpaca_accounts(self.user, timezone.now())
        self.assertFalse(data["connected"])
        self.assertIsNone(data["equity"])

    def test_alpaca_totals_and_freshness(self):
        now = timezone.now()
        BrokerConnection.objects.create(user=self.user, label="fresh", last_synced=now, account={
            "equity": 100000.0, "last_equity": 99500.0, "position_count": 2, "buying_power": 200000.0})
        BrokerConnection.objects.create(user=self.user, label="old", last_synced=now - timedelta(hours=2), account={
            "equity": 50000.0, "last_equity": 50000.0, "position_count": 1})
        data = overview_data.alpaca_accounts(self.user, now)
        self.assertEqual((data["equity"], data["day_change"], data["positions"]), (150000.0, 500.0, 3))
        stale = {c["label"]: c["stale"] for c in data["connections"]}
        self.assertEqual(stale, {"fresh": False, "old": True})

    def test_alpaca_day_change_missing_without_last_equity(self):
        BrokerConnection.objects.create(user=self.user, label="x", last_synced=timezone.now(), account={"equity": 1000.0})
        self.assertIsNone(overview_data.alpaca_accounts(self.user, timezone.now())["day_change"])

    def test_central_ai_offline_with_nothing(self):
        self.assertEqual(overview_data.central_ai(timezone.now())["state"], "offline")

    def test_central_ai_standby_with_recent_decision(self):
        make_decision(self.aapl)
        data = overview_data.central_ai(timezone.now())
        self.assertEqual(data["state"], "standby")
        self.assertEqual(data["last_decision"]["symbol"], "AAPL")

    def test_central_ai_online_with_fresh_heartbeat(self):
        cache.set("worker_heartbeat", time.time())
        self.assertEqual(overview_data.central_ai(timezone.now())["state"], "online")

    def test_weekly_pnl_groups_by_week_and_fills_gaps(self):
        now = timezone.now().replace(year=2026, month=12, day=3, hour=12)
        make_entry(self.user, self.aapl, 10.0, 1.0, exit_time=now - timedelta(days=1))
        make_entry(self.user, self.aapl, -4.0, -1.0, exit_time=now - timedelta(days=8))
        data = overview_data.weekly_pnl(self.user, now)
        self.assertEqual(len(data["labels"]), 12)
        self.assertEqual((data["values"][-2], data["values"][-1]), (-4.0, 10.0))
        self.assertTrue(data["has_data"])

    def test_weekly_pnl_ignores_entries_older_than_twelve_weeks(self):
        now = timezone.now()
        make_entry(self.user, self.aapl, 99.0, 1.0, exit_time=now - timedelta(weeks=20))
        data = overview_data.weekly_pnl(self.user, now)
        self.assertFalse(data["has_data"])
        self.assertEqual(sum(data["values"]), 0)

    def test_overview_api_requires_login_and_has_shape(self):
        self.assertIn(self.client.get("/api/dashboard/overview/").status_code, (401, 403))
        self.client.force_login(self.user)
        data = self.client.get("/api/dashboard/overview/").json()
        for key in ("internal", "alpaca", "central_ai", "weekly_pnl"):
            self.assertIn(key, data)


class PerformanceTests(SeededCase):
    def test_r_stats_empty(self):
        s = r_stats([])
        self.assertEqual((s["n"], s["reliability"]), (0, "no data"))

    def test_r_stats_values_and_reliability(self):
        s = r_stats([2.0, -1.0, 2.0, -1.0, 2.0])
        self.assertAlmostEqual(s["mean_r"], 0.8)
        self.assertAlmostEqual(s["win_rate"], 0.6)
        self.assertGreater(s["t_naive"], 0)
        self.assertIn("too few", s["reliability"])

    def test_flat_metrics_flattens_one_level_and_limits(self):
        out = flat_metrics({"auc": 0.5123456, "holdout": {"t": 1.5, "deep": {"x": 1}}, "note": "ok"}, limit=3)
        self.assertEqual(out, {"auc": 0.5123, "holdout.t": 1.5, "note": "ok"})

    def test_models_section_keeps_newest_per_algorithm_and_side(self):
        ModelVersion.objects.create(algorithm="xgboost", side="long", status="rejected", reason="old")
        newest = ModelVersion.objects.create(algorithm="xgboost", side="long", status="validated")
        ModelVersion.objects.create(algorithm="forest", side="long", status="rejected")
        ModelCheck.objects.create(model_version=newest, trades=40, degraded=False)
        data = performance_data.models_section()
        self.assertEqual(data["total_attempts"], 3)
        self.assertEqual(data["attempts"], {"rejected": 2, "validated": 1})
        by_algo = {r["algorithm"]: r for r in data["latest"]}
        self.assertEqual(by_algo["xgboost"]["status"], "validated")
        self.assertEqual(len(by_algo["xgboost"]["checks"]), 1)

    def test_strategies_section_keeps_newest_per_key_and_variant(self):
        base = dict(key="breakout", variant="default", name="Breakout", stop_mult=1.5, target_rr=2.0, horizon=24)
        StrategyVersion.objects.create(status="validated", **base)
        StrategyVersion.objects.create(status="retired", **base)
        data = performance_data.strategies_section()
        self.assertEqual((len(data["latest"]), data["latest"][0]["status"]), (1, "retired"))
        self.assertEqual(data["total_attempts"], 2)

    def test_signals_section_uses_resolved_only_and_buckets_by_score(self):
        for status, r, score in (("target_hit", 2.0, 0.72), ("stop_hit", -1.0, 0.72), ("open", None, 0.9),
                                 ("target_hit", 2.0, 0.85)):
            SignalOutcome.objects.create(decision=make_decision(self.aapl, score), status=status, r_multiple=r)
        data = performance_data.signals_section()
        self.assertEqual(data["stats"]["n"], 3)
        buckets = {c["label"]: c for c in data["calibration"]}
        self.assertEqual(buckets["0.70 to 0.75"]["n"], 2)
        self.assertEqual(buckets["0.80 to 1.00"]["n"], 1)

    def test_journal_section_splits_sources_and_computes_profit_factor(self):
        make_entry(self.user, self.aapl, 30.0, 1.5, source="scan")
        make_entry(self.user, self.aapl, -10.0, -1.0, source="scan")
        make_entry(self.user, self.aapl, 5.0, 0.5, source="manual")
        data = performance_data.journal_section(self.user)
        self.assertEqual((data["all"]["trades"], data["scan"]["trades"], data["manual"]["trades"]), (3, 2, 1))
        self.assertEqual(data["scan"]["profit_factor"], 3.0)

    def test_backtests_section_ignores_failed_runs(self):
        BacktestRun.objects.create(kind="replay", strategy="breakout", status="completed",
                                   results={"verdict": "not promising", "trades": 12})
        BacktestRun.objects.create(kind="replay", strategy="breakout", status="failed")
        data = performance_data.backtests_section()
        self.assertEqual(len(data["latest"]), 1)
        self.assertEqual(data["latest"][0]["verdict"], "not promising")
        self.assertEqual(data["counts"], {"completed": 1, "failed": 1})

    def test_headline_states_no_validation_plainly(self):
        data = performance_data.build_performance(self.user)
        self.assertIn("No model or strategy has passed validation", data["headline"]["text"])
        self.assertIn("too few", data["headline"]["forward"])

    def test_performance_api_requires_login_and_has_shape(self):
        self.assertIn(self.client.get("/api/dashboard/performance/").status_code, (401, 403))
        self.client.force_login(self.user)
        data = self.client.get("/api/dashboard/performance/").json()
        for key in ("headline", "models", "strategies", "signals", "journal", "backtests"):
            self.assertIn(key, data)


class PageTests(SeededCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def test_bots_page_is_real(self):
        resp = self.client.get("/bots/")
        self.assertTemplateUsed(resp, "dashboard/bots.html")
        self.assertNotContains(resp, "planned for Phase")

    def test_ai_performance_page_is_real(self):
        resp = self.client.get("/ai-performance/")
        self.assertTemplateUsed(resp, "dashboard/ai_performance.html")
        self.assertNotContains(resp, "planned for Phase")

    def test_overview_has_no_placeholder_cards(self):
        resp = self.client.get("/")
        self.assertNotContains(resp, "Available after Phase 12")
        self.assertContains(resp, "pb-internal")

    def test_sidebar_links_to_trade_execution(self):
        self.assertContains(self.client.get("/bots/"), 'href="/execution/"')