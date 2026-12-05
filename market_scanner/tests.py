from django.test import TestCase

# Create your tests here.
import os
from datetime import datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone as dj_timezone

from central_intelligence.models import Decision
from market_data.models import Instrument
from market_data.types import CandleData
from prediction_engine.tests import synthetic_ohlcv
from technical_analysis.tests import MOCK_ONLY

from .models import ScanResult, ScanRun
from .prescreen import score_candidate
from .scan import ScanAlreadyRunning, SkipInstrument, default_screener, run_scan
from .tasks import run_scan_task

UTC = timezone.utc


def readings(bias="bullish", **overrides):
    d = bias
    analysis = {
        "signals": {"trend": d, "macd_state": d, "di_direction": d, "adx_state": "trending",
                    "ichimoku_cloud_position": "above" if d == "bullish" else "below",
                    "rsi_state": "neutral", "stochastic_state": "neutral", "macd_cross": None,
                    "stochastic_cross": None, "bollinger_position": "inside"},
        "indicators": {"close": 100.0, "atr_14": 1.0},
        "volatility": {"regime": "normal", "squeeze": False, "last_candle_range_ratio": 1.0},
        "volume": {"available": True, "state": "normal", "price_vs_obv": "confirming", "relative_volume": 1.0},
    }
    structure = {"trend": d, "last_event": {"type": "BOS", "direction": d, "bars_ago": 3},
                 "support_resistance": {"nearest_support": None, "nearest_resistance": None}}
    for key, value in overrides.items():
        target = structure if key == "structure" else analysis
        if key == "structure":
            structure.update(value)
        else:
            analysis[key] = value
    return analysis, structure


class PrescreenTests(SimpleTestCase):
    def test_a_fully_aligned_bullish_setup_scores_high(self):
        result = score_candidate(*readings("bullish"))
        self.assertEqual(result["bias"], "bullish")
        self.assertGreaterEqual(result["score"], 0.95)
        self.assertIn("trend_continuation", result["tags"])
        self.assertEqual(set(result["components"]), {"trend_alignment", "momentum", "trend_strength",
                                                     "room", "volatility", "fresh_break", "volume"})

    def test_mixed_signals_give_no_bias_and_a_zero_score(self):
        analysis, structure = readings("bullish")
        analysis["signals"].update({"macd_state": "bearish", "di_direction": "bearish"})
        structure["trend"] = None
        result = score_candidate(analysis, structure)
        self.assertEqual((result["bias"], result["score"]), (None, 0.0))

    def test_a_nearby_obstacle_lowers_the_room_component(self):
        free = score_candidate(*readings("bearish"))
        blocked_analysis, blocked_structure = readings("bearish")
        blocked_structure["support_resistance"]["nearest_support"] = {"level": 99.2, "touches": 3}
        blocked = score_candidate(blocked_analysis, blocked_structure)
        self.assertEqual(free["bias"], "bearish")
        self.assertEqual(free["components"]["room"]["value"], 1.0)
        self.assertAlmostEqual(blocked["components"]["room"]["value"], 0.267, places=3)
        self.assertLess(blocked["score"], free["score"])

    def test_unavailable_volume_is_left_out_and_weights_renormalised(self):
        analysis, structure = readings("bullish")
        analysis["volume"] = {"available": False}
        result = score_candidate(analysis, structure)
        self.assertNotIn("volume", result["components"])
        self.assertAlmostEqual(result["score"], 1.0, places=3)

        analysis["volume"] = {"available": True, "state": "normal", "price_vs_obv": "bearish_divergence"}
        self.assertLess(score_candidate(analysis, structure)["score"], 1.0)

    def test_tags(self):
        analysis, structure = readings("bullish")
        structure["last_event"] = {"type": "CHoCH", "direction": "bearish", "bars_ago": 2}
        analysis["volatility"] = {"regime": "high", "squeeze": True, "last_candle_range_ratio": 4.5}
        analysis["signals"].update({"bollinger_position": "above_upper", "macd_cross": "bullish_cross"})
        tags = score_candidate(analysis, structure)["tags"]
        for expected in ("reversal", "breakout", "momentum", "volatility_spike", "anomaly"):
            self.assertIn(expected, tags)


def make_instruments(*symbols, market="forex"):
    return [Instrument.objects.create(symbol=s, name=s, market=market) for s in symbols]


def make_screener(scores, skip=(), fail=()):
    def screen(instrument, now):
        if instrument.symbol in skip:
            raise SkipInstrument("market closed")
        if instrument.symbol in fail:
            raise RuntimeError("boom")
        return {"score": scores[instrument.symbol], "bias": "bullish", "tags": ["momentum"],
                "components": {}, "price": 1.0}
    return screen


def make_analyser(actions, fail=()):
    calls = []

    def analyse(instrument, timeframe, user):
        if instrument.symbol in fail:
            raise RuntimeError("analysis failed")
        action = actions.get(instrument.symbol, "NO TRADE")
        score = 0.8 if action in ("BUY", "SELL") else 0.5
        decision = Decision.objects.create(
            user=user, instrument=instrument, trade_timeframe=timeframe, action=action, evidence_score=score,
            data_type="historical",
            payload={"action": action, "explanation": f"{action} {instrument.symbol}",
                     "report": {"headline": f"{action} {instrument.symbol} on {timeframe}"}, "trade_plan": None})
        calls.append(instrument.symbol)
        return {"id": decision.id, "action": action, "evidence": {"score": score}}

    analyse.calls = calls
    return analyse


class ScanRunnerTests(TestCase):
    SCORES = {"AAA": 0.9, "BBB": 0.8, "CCC": 0.7, "DDD": 0.6, "EEE": 0.5, "FFF": 0.3}

    def test_only_the_top_candidates_are_analysed_and_ranking_favours_decisions(self):
        make_instruments(*self.SCORES)
        analyser = make_analyser({"AAA": "HOLD", "BBB": "BUY", "CCC": "NO TRADE"})
        run = run_scan(screener=make_screener(self.SCORES), analyser=analyser, top_n=3, sleep=0)

        self.assertEqual(analyser.calls, ["AAA", "BBB", "CCC"])  # the three best pre-screen scores
        by_symbol = {r.instrument.symbol: r for r in run.results.all()}
        self.assertEqual({s: r.rank for s, r in by_symbol.items()},
                         {"BBB": 1, "AAA": 2, "CCC": 3, "DDD": 4, "EEE": 5, "FFF": 6})
        self.assertEqual(by_symbol["BBB"].status, "analysed")
        self.assertEqual(by_symbol["DDD"].status, "screened")  # a good score, but outside the top 3
        self.assertEqual(by_symbol["FFF"].status, "screened")
        self.assertIsNotNone(by_symbol["BBB"].decision)
        self.assertEqual((run.status, run.screened, run.analysed, run.skipped, run.errors),
                         ("completed", 6, 3, 0, 0))

    def test_candidates_below_the_minimum_score_are_never_analysed(self):
        make_instruments("AAA", "BBB")
        analyser = make_analyser({})
        run = run_scan(screener=make_screener({"AAA": 0.2, "BBB": 0.4}), analyser=analyser, sleep=0)
        self.assertEqual(analyser.calls, [])
        self.assertEqual((run.status, run.analysed, run.screened), ("completed", 0, 2))

    def test_skipped_and_failed_instruments_are_recorded_without_stopping_the_scan(self):
        make_instruments("XXX", "YYY", "ZZZ")
        run = run_scan(screener=make_screener({"ZZZ": 0.9}, skip=("XXX",), fail=("YYY",)),
                       analyser=make_analyser({}), sleep=0)
        by_symbol = {r.instrument.symbol: r for r in run.results.all()}
        self.assertEqual((by_symbol["XXX"].status, by_symbol["XXX"].detail), ("skipped", "market closed"))
        self.assertEqual(by_symbol["YYY"].status, "error")
        self.assertIn("boom", by_symbol["YYY"].detail)
        self.assertEqual(by_symbol["ZZZ"].status, "analysed")
        self.assertEqual((run.skipped, run.errors, run.analysed), (1, 1, 1))

    def test_a_failed_full_analysis_is_isolated(self):
        make_instruments("AAA", "BBB")
        run = run_scan(screener=make_screener({"AAA": 0.9, "BBB": 0.8}),
                       analyser=make_analyser({"AAA": "BUY"}, fail=("BBB",)), sleep=0)
        by_symbol = {r.instrument.symbol: r for r in run.results.all()}
        self.assertEqual(by_symbol["AAA"].status, "analysed")
        self.assertEqual(by_symbol["BBB"].status, "error")
        self.assertIsNone(by_symbol["BBB"].rank)
        self.assertEqual(run.status, "completed")

    def test_overlapping_scans_are_refused_and_dead_runs_are_expired(self):
        make_instruments("AAA")
        stuck = ScanRun.objects.create(status="running")
        with self.assertRaises(ScanAlreadyRunning):
            run_scan(screener=make_screener({"AAA": 0.9}), analyser=make_analyser({}), sleep=0)

        ScanRun.objects.filter(pk=stuck.pk).update(started_at=dj_timezone.now() - timedelta(hours=2))
        run = run_scan(screener=make_screener({"AAA": 0.9}), analyser=make_analyser({}), sleep=0)
        stuck.refresh_from_db()
        self.assertEqual(stuck.status, "failed")
        self.assertEqual(run.status, "completed")

    @override_settings(MARKET_DATA=MOCK_ONLY)
    def test_default_screener_skips_closed_markets_and_sample_data(self):
        stock = Instrument.objects.create(symbol="AAPL", name="Apple", market="stocks")
        forex = Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")
        with self.assertRaisesMessage(SkipInstrument, "Thanksgiving"):
            default_screener(stock, datetime(2026, 11, 26, 15, 0, tzinfo=UTC))
        with self.assertRaisesMessage(SkipInstrument, "sample data"):
            default_screener(forex, datetime(2026, 1, 6, 14, 0, tzinfo=UTC))

    def test_default_screener_scores_real_looking_candles(self):
        class FakeService:
            def get_candles(self, instrument, timeframe, limit=300, use_cache=True):
                frame = synthetic_ohlcv(320)
                candles = [CandleData(ts.to_pydatetime(), r.open, r.high, r.low, r.close, r.volume)
                           for ts, r in frame.iterrows()]
                return SimpleNamespace(candles=candles, data_type="historical", source="yahoo")

        forex = Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")
        providers = {"PROVIDERS": {"forex": "yahoo"}, "CACHE_SECONDS": {"1h": 60}}
        with self.settings(MARKET_DATA=providers), \
                patch("market_scanner.scan.MarketDataService", return_value=FakeService()):
            result = default_screener(forex, datetime(2026, 1, 14, 8, 30, tzinfo=UTC))
        self.assertTrue(0.0 <= result["score"] <= 1.0)
        self.assertIn(result["bias"], (None, "bullish", "bearish"))
        self.assertEqual(result["source"], "yahoo")
        self.assertIn("last_timestamp", result)


class ScannerApiTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("tester", "tester@example.com", "a-long-test-password-1")
        self.client.force_login(self.user)

    def test_requires_login(self):
        self.client.logout()
        self.assertEqual(self.client.get("/api/scanner/latest/").status_code, 403)

    def test_latest_returns_ranked_results_and_skipped_separately(self):
        a, b, c = make_instruments("AAA", "BBB", "CCC")
        decision = Decision.objects.create(user=self.user, instrument=a, trade_timeframe="1h", action="BUY",
                                           evidence_score=0.8,
                                           payload={"explanation": "BUY AAA", "trade_plan": {"entry": 1.0},
                                                    "report": {"headline": "BUY AAA on 1h"}})
        run = ScanRun.objects.create(status="completed", instruments_total=3, screened=2, analysed=1, skipped=1)
        ScanResult.objects.create(run=run, instrument=b, status="screened", rank=2, prescreen_score=0.6, bias="bullish")
        ScanResult.objects.create(run=run, instrument=a, status="analysed", rank=1, prescreen_score=0.9,
                                  bias="bullish", action="BUY", evidence_score=0.8, decision=decision)
        ScanResult.objects.create(run=run, instrument=c, status="skipped", detail="market closed")

        body = self.client.get("/api/scanner/latest/").json()
        self.assertEqual([r["symbol"] for r in body["results"]], ["AAA", "BBB"])
        first = body["results"][0]
        self.assertEqual((first["action"], first["headline"], first["decision_id"]), ("BUY", "BUY AAA on 1h", decision.id))
        self.assertEqual(body["skipped"], [{"symbol": "CCC", "market": "forex", "detail": "market closed"}])
        self.assertEqual(body["run"]["counts"]["analysed"], 1)

    def test_latest_with_no_runs(self):
        self.assertEqual(self.client.get("/api/scanner/latest/").json(), {"run": None, "results": [], "skipped": []})

    def test_run_endpoint_queues_the_task(self):
        with patch("market_scanner.api.run_scan_task.apply_async") as queued:
            response = self.client.post("/api/scanner/run/")
        self.assertEqual(response.status_code, 202)
        kwargs = queued.call_args.kwargs["kwargs"]
        self.assertEqual((kwargs["trigger"], kwargs["user_id"]), ("manual", self.user.id))

    def test_run_endpoint_refuses_when_a_scan_is_running(self):
        ScanRun.objects.create(status="running")
        with patch("market_scanner.api.run_scan_task.apply_async") as queued:
            response = self.client.post("/api/scanner/run/")
        self.assertEqual(response.status_code, 409)
        queued.assert_not_called()

    def test_run_endpoint_reports_an_unreachable_worker(self):
        with patch("market_scanner.api.run_scan_task.apply_async", side_effect=ConnectionError("no redis")):
            response = self.client.post("/api/scanner/run/")
        self.assertEqual(response.status_code, 503)
        self.assertIn("docker compose up -d", response.json()["detail"])


class CeleryConfigTests(TestCase):
    def test_task_wrapper_reports_the_run_or_the_skip(self):
        with patch("market_scanner.tasks.run_scan", return_value=SimpleNamespace(id=7, status="completed")):
            self.assertEqual(run_scan_task.apply(kwargs={"trigger": "manual"}).get(),
                             {"run_id": 7, "status": "completed"})
        with patch("market_scanner.tasks.run_scan", side_effect=ScanAlreadyRunning("busy")):
            self.assertEqual(run_scan_task.apply().get(), {"skipped": "a scan is already running"})

    def test_hourly_beat_schedule(self):
        entry = settings.CELERY_BEAT_SCHEDULE["hourly-scan"]
        self.assertEqual(entry["task"], "market_scanner.run_scan")

    def test_celery_app_knows_the_task_and_the_broker(self):
        from config.celery import app
        self.assertIn("market_scanner.run_scan", app.tasks)
        self.assertTrue(str(app.conf.broker_url).startswith("redis://"))

    def test_docker_compose_defines_a_local_only_redis(self):
        text = (Path(settings.BASE_DIR) / "docker-compose.yml").read_text()
        self.assertIn("redis:7", text)
        self.assertIn("127.0.0.1:6379:6379", text)


class RunScanCommandTests(TestCase):
    def test_command_prints_a_summary(self):
        (instrument,) = make_instruments("AAA")
        run = ScanRun.objects.create(status="completed", screened=1, analysed=1)
        ScanResult.objects.create(run=run, instrument=instrument, status="analysed", rank=1,
                                  prescreen_score=0.9, action="BUY")
        out = StringIO()
        with patch("market_scanner.management.commands.run_scan.run_scan", return_value=run):
            call_command("run_scan", stdout=out)
        self.assertIn("completed: 1 screened, 1 analysed", out.getvalue())
        self.assertIn("AAA", out.getvalue())
        self.assertIn("BUY", out.getvalue())