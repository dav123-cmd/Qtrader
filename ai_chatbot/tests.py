from django.test import TestCase

# Create your tests here.
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings

from central_intelligence.decision import decide
from central_intelligence.models import Decision
from central_intelligence.report import build_report
from central_intelligence.test_decision_helpers import NOW, make_evidence
from market_data.models import Instrument
from technical_analysis.tests import MOCK_ONLY

from .calculations import CalculationError, position_size
from .models import Conversation, Message
from .parser import parse
from .responders import HELP_TEXT, RuleBasedResponder

CATALOG = [
    ("EURUSD", "Euro / US Dollar", "forex"), ("GBPUSD", "British Pound / US Dollar", "forex"),
    ("USDJPY", "US Dollar / Japanese Yen", "forex"), ("BTCUSD", "Bitcoin", "crypto"),
    ("ETHUSD", "Ethereum", "crypto"), ("XAUUSD", "Gold", "commodities"),
    ("XAGUSD", "Silver", "commodities"), ("AAPL", "Apple", "stocks"), ("SPX500", "S&P 500", "indices"),
]


class ParserTests(SimpleTestCase):
    def p(self, text):
        return parse(text, CATALOG)

    def test_analyse_with_slash_pair(self):
        parsed = self.p("Analyse EUR/USD")
        self.assertEqual((parsed.intent, parsed.instruments), ("analyse", ["EURUSD"]))

    def test_names_and_timeframe(self):
        parsed = self.p("Analyze bitcoin on the 4h")
        self.assertEqual((parsed.intent, parsed.instruments, parsed.timeframe), ("analyse", ["BTCUSD"], "4h"))
        self.assertEqual(self.p("analyse eurusd on the 15 minute").timeframe, "15m")

    def test_compare(self):
        parsed = self.p("Compare Gold and Silver")
        self.assertEqual((parsed.intent, parsed.instruments), ("compare", ["XAUUSD", "XAGUSD"]))

    def test_scan_variants(self):
        self.assertEqual(self.p("Scan the Forex market").market, "forex")
        for text in ("Scan the Forex market", "Find potential crypto opportunities",
                     "Identify the strongest trading setup today", "Find potential breakout opportunities"):
            self.assertEqual(self.p(text).intent, "scan", text)
        self.assertEqual(self.p("Find potential crypto opportunities").market, "crypto")

    def test_explain_and_multi_timeframe(self):
        explain = self.p("Explain why BTC is bullish")
        self.assertEqual((explain.intent, explain.instruments), ("explain", ["BTCUSD"]))
        mtf = self.p("Analyse GBP/USD using multiple timeframes")
        self.assertEqual((mtf.intent, mtf.instruments), ("mtf", ["GBPUSD"]))
        bare = self.p("why?")
        self.assertEqual((bare.intent, bare.instruments), ("explain", []))

    def test_unavailable_intents(self):
        for text, intent in [
            ("Review my trading strategy", "review"),
            ("What mistakes have I repeatedly made?", "review"),
    
            ("What is the current market sentiment?", "sentiment"),
            ("Continue with the strategy we discussed last week.", "memory_recall"),
        ]:
            self.assertEqual(self.p(text).intent, intent, text)

    def test_recent_decisions_and_help(self):
        self.assertEqual(self.p("Evaluate my previous trading decisions").intent, "recent_decisions")
        self.assertEqual(self.p("help").intent, "help")
        self.assertEqual(self.p("hello").intent, "help")

    def test_position_size_numbers(self):
        parsed = self.p("Calculate position size for EURUSD balance 10,000 risk 1% entry 1.0850 stop 1.0820")
        self.assertEqual(parsed.intent, "position_size")
        self.assertEqual(parsed.instruments, ["EURUSD"])
        self.assertEqual(parsed.numbers, {"balance": 10000.0, "risk_pct": 1.0, "entry": 1.085, "stop": 1.082})

    def test_unknown_text(self):
        self.assertEqual(self.p("blah blah").intent, "unknown")
        self.assertEqual(self.p("tell me a joke").intent, "unknown")

    def test_unsupported_timeframe_is_flagged(self):
        parsed = self.p("analyse eurusd daily")
        self.assertEqual((parsed.intent, parsed.timeframe, parsed.unsupported_timeframe),
                         ("analyse", None, "daily"))

    def test_no_false_instrument_matches(self):
        self.assertEqual(self.p("I know down trend and the solution").instruments, [])
        self.assertEqual(self.p("what is the us dollar index doing").instruments, [])


class CalculationTests(SimpleTestCase):
    def test_eurusd(self):
        r = position_size("EURUSD", "forex", 10000, 1, 1.0850, 1.0820)
        self.assertEqual(r["risk_amount"], 100.0)
        self.assertAlmostEqual(r["units"], 33333.33, places=1)
        self.assertAlmostEqual(r["lots"], 0.3333, places=3)

    def test_usd_base_pair(self):
        r = position_size("USDJPY", "forex", 10000, 1, 150.0, 149.5)
        self.assertAlmostEqual(r["units"], 30000.0, places=1)
        self.assertAlmostEqual(r["lots"], 0.3, places=3)
        self.assertAlmostEqual(r["notional"], 30000.0, places=1)

    def test_gold(self):
        r = position_size("XAUUSD", "commodities", 10000, 1, 2000, 1990)
        self.assertAlmostEqual(r["units"], 10.0)
        self.assertIsNone(r["lots"])

    def test_stocks_round_down_to_whole_shares(self):
        r = position_size("AAPL", "stocks", 10000, 1, 200, 197)
        self.assertEqual(r["units"], 33)
        self.assertEqual(r["actual_risk"], 99.0)

    def test_cross_pair_is_refused(self):
        with self.assertRaises(CalculationError):
            position_size("GBPJPY", "forex", 10000, 1, 190.0, 189.0)

    def test_invalid_inputs(self):
        with self.assertRaises(CalculationError):
            position_size("EURUSD", "forex", 10000, 1, 1.085, 1.085)
        with self.assertRaises(CalculationError):
            position_size("EURUSD", "forex", -5, 1, 1.085, 1.08)


class ResponderTests(SimpleTestCase):
    def test_help(self):
        self.assertEqual(RuleBasedResponder().render({"kind": "help", "unknown": False}), HELP_TEXT)
        self.assertIn("did not understand", RuleBasedResponder().render({"kind": "help", "unknown": True}))

    def test_analysis_text_comes_from_the_report(self):
        evidence = make_evidence()
        decision = decide(evidence, now=NOW)
        decision["report"] = build_report(decision, evidence)
        text = RuleBasedResponder().render({"kind": "analysis", "decision": decision, "timeframe_note": None})
        self.assertIn("BUY EURUSD on 1h", text)
        self.assertIn("Supports:", text)
        self.assertIn("Invalidated by:", text)

    def test_unavailable_names_the_phase(self):
        text = RuleBasedResponder().render({
            "kind": "unavailable", "feature": "Scanning", "planned": "Phase 9", "alternative": "Try X."})
        self.assertIn("not available yet", text)
        self.assertIn("Phase 9", text)


@override_settings(MARKET_DATA=MOCK_ONLY, CHATBOT={"RESPONDER": "rule"})
class ChatApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user("tester", "tester@example.com", "a-long-test-password-1")
        Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")
        Instrument.objects.create(symbol="GBPUSD", name="British Pound / US Dollar", market="forex")
        self.client.force_login(self.user)

    def say(self, text, conversation_id=None):
        return self.client.post("/api/chat/message/", {"text": text, "conversation_id": conversation_id},
                                content_type="application/json")

    def test_requires_login(self):
        self.client.logout()
        self.assertEqual(self.say("hello").status_code, 403)

    def test_analyse_creates_conversation_and_decision(self):
        body = self.say("Analyse EUR/USD").json()
        self.assertEqual(body["reply"]["intent"], "analyse")
        self.assertIn("NO TRADE EURUSD", body["reply"]["content"])  # mock data is "sample", so it is blocked
        self.assertEqual(Conversation.objects.filter(user=self.user).count(), 1)
        self.assertEqual(Message.objects.count(), 2)
        self.assertEqual(Decision.objects.filter(user=self.user).count(), 1)

    def test_follow_up_why_uses_context_and_reuses_the_decision(self):
        first = self.say("Analyse EURUSD").json()
        second = self.say("why?", first["conversation_id"]).json()
        self.assertEqual(second["reply"]["intent"], "explain")
        self.assertIn("Full reasoning for EURUSD", second["reply"]["content"])
        self.assertEqual(Decision.objects.filter(user=self.user).count(), 1)

    def test_compare_runs_both_instruments(self):
        body = self.say("Compare EURUSD and GBPUSD").json()
        self.assertIn("EURUSD", body["reply"]["content"])
        self.assertIn("GBPUSD", body["reply"]["content"])
        self.assertEqual(Decision.objects.filter(user=self.user).count(), 2)

    def test_unavailable_feature_is_honest(self):
        body = self.say("Review my trading strategy").json()
        self.assertIn("not available yet", body["reply"]["content"])

    def test_position_size_asks_for_missing_inputs_then_calculates(self):
        first = self.say("Calculate my position size").json()
        self.assertIn("balance", first["reply"]["content"])
        second = self.say("Position size for EURUSD balance 10000 risk 1% entry 1.0850 stop 1.0820").json()
        self.assertIn("33,333", second["reply"]["content"])
        self.assertIn("standard lots", second["reply"]["content"])

    def test_conversation_list_detail_and_ownership(self):
        body = self.say("help").json()
        listing = self.client.get("/api/chat/conversations/").json()
        self.assertEqual(len(listing["conversations"]), 1)
        detail = self.client.get(f"/api/chat/conversations/{body['conversation_id']}/").json()
        self.assertEqual([m["role"] for m in detail["messages"]], ["user", "assistant"])

        other = get_user_model().objects.create_user("other", "o@example.com", "another-long-password-1")
        foreign = Conversation.objects.create(user=other, title="private")
        self.assertEqual(self.client.get(f"/api/chat/conversations/{foreign.id}/").status_code, 404)

    def test_input_validation(self):
        self.assertEqual(self.say("   ").status_code, 400)
        self.assertEqual(self.say("x" * 501).status_code, 400)
        self.assertEqual(self.say("hello", 9999).status_code, 404)