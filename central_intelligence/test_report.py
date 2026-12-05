import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings

from market_data.models import Instrument
from technical_analysis.tests import MOCK_ONLY

from .decision import decide
from .report import build_report, render_text
from .risk import assess_risk
from .test_decision_helpers import NOW, make_evidence


def report_for(evidence, now=NOW):
    decision = decide(evidence, now=now)
    decision["risk"] = assess_risk(decision, None)
    return decision, build_report(decision, evidence)


def find(report, section_key, label_prefix):
    for section in report["sections"]:
        if section["key"] == section_key:
            for item in section["items"]:
                if item["label"].startswith(label_prefix):
                    return item
    return None


class ReportTests(SimpleTestCase):
    def test_buy_report_structure(self):
        decision, report = report_for(make_evidence())
        self.assertEqual(report["headline"], "BUY EURUSD on 1h")
        self.assertEqual(decision["thresholds"]["min_score"], 0.7)
        self.assertEqual(len(report["key_drivers_for"]), 3)
        self.assertEqual(report["key_drivers_for"][0]["name"], "timeframe agreement")
        self.assertEqual(report["key_concerns"], [])
        invalidation = " ".join(report["triggers"]["invalidation"])
        self.assertIn("97.75", invalidation)   # the stop
        self.assertIn("98.0", invalidation)    # the last swing low
        keys = [s["key"] for s in report["sections"]]
        for expected in ("trend", "momentum", "structure", "conditions", "data"):
            self.assertIn(expected, keys)
        self.assertNotIn("market", keys)
        self.assertTrue(any("Execution is disabled" in line for line in report["risk"]))

    def test_stances_are_relative_to_the_direction(self):
        evidence = make_evidence("bullish")
        evidence["mtf"]["timeframes"][3]["bias"] = "bearish"   # the 15m timeframe disagrees
        _, report = report_for(evidence)
        self.assertEqual(find(report, "trend", "1d")["stance"], "supports")
        self.assertEqual(find(report, "trend", "15m")["stance"], "opposes")

        _, bearish = report_for(make_evidence("bearish"))
        self.assertEqual(find(bearish, "momentum", "MACD")["stance"], "supports")

    def test_hold_explains_what_would_change_it(self):
        evidence = make_evidence()
        evidence["analysis"]["signals"] = {"trend": "bearish", "macd_state": "bearish", "adx_state": "ranging"}
        evidence["structure"]["trend"] = None
        decision, report = report_for(evidence)
        self.assertEqual(decision["action"], "HOLD")
        change = " ".join(report["triggers"]["would_change"])
        self.assertIn("0.70", change)
        self.assertIn("trade timeframe structure", change)
        self.assertEqual(report["triggers"]["invalidation"], [])
        self.assertTrue(any(c["name"] == "trade timeframe structure" for c in report["key_concerns"]))

    def test_no_trade_blockers_map_to_actions(self):
        sample = make_evidence()
        sample["analysis"]["meta"]["data_type"] = "sample"
        decision, report = report_for(sample)
        self.assertEqual(decision["action"], "NO TRADE")
        self.assertIn("real data provider", " ".join(report["triggers"]["would_change"]))
        self.assertEqual(report["key_drivers_for"], [])

        _, stale = report_for(make_evidence(), now=NOW + timedelta(hours=10))
        self.assertIn("fresh", " ".join(stale["triggers"]["would_change"]))

    def test_market_context_items(self):
        evidence = make_evidence()
        evidence["market_view"] = {
            "name": "stocks", "facts": {"state": "open", "active": ["a", "b"]},
            "notes": ["Early close today (13:00 New York)."],
            "warnings": ["The first 15 minutes after the open are often volatile."],
            "blockers": [], "not_assessed": [], "config_overrides": {},
        }
        _, report = report_for(evidence)
        self.assertEqual(find(report, "market", "Warning")["stance"], "caution")
        self.assertEqual(find(report, "market", "Note")["stance"], "info")
        self.assertTrue(any(c["name"] == "warning" for c in report["key_concerns"]))

    def test_caveats_always_include_backtesting(self):
        _, report = report_for(make_evidence())
        self.assertTrue(any("backtested" in c for c in report["caveats"]))

    def test_delayed_feed_adds_caveat_and_caution(self):
        evidence = make_evidence(feed="delayed")
        _, report = report_for(evidence)
        self.assertEqual(find(report, "data", "Source")["stance"], "caution")
        self.assertTrue(any("delayed" in c for c in report["caveats"]))

    def test_text_rendering_and_json(self):
        _, report = report_for(make_evidence())
        text = render_text(report)
        for expected in ("BUY EURUSD on 1h", "Supports:", "What would change this:",
                         "Invalidated by:", "Caveats:"):
            self.assertIn(expected, text)
        json.dumps(report)


@override_settings(MARKET_DATA=MOCK_ONLY)
class ReportApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            "tester", "tester@example.com", "a-long-test-password-1"
        )
        Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")
        self.client.force_login(self.user)

    def decide(self):
        return self.client.post("/api/central-ai/decide/", {"symbol": "EURUSD"},
                                content_type="application/json").json()

    def test_decision_contains_report_and_text(self):
        body = self.decide()
        self.assertEqual(body["report"]["headline"], "NO TRADE EURUSD on 1h")
        self.assertIn("NO TRADE EURUSD on 1h", body["report_text"])

    def test_report_endpoint(self):
        body = self.decide()
        response = self.client.get(f"/api/central-ai/decisions/{body['id']}/report/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("NO TRADE", response.json()["text"])

    def test_report_endpoint_unknown_id(self):
        self.assertEqual(self.client.get("/api/central-ai/decisions/9999/report/").status_code, 404)