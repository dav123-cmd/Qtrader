import os
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

from central_intelligence.decision import decide
from central_intelligence.report import build_report, render_text
from central_intelligence.test_decision_helpers import NOW, make_evidence
from market_data.models import Instrument
from technical_analysis.tests import MOCK_ONLY

from .claude_responder import ClaudeResponder
from .models import LlmCall
from .responders import HELP_TEXT, RuleBasedResponder
from .validation import check_output

GOOD_TEXT = "BUY EURUSD on 1h, evidence score 1.00. Entry about 100.0, stop 97.75, target 104.5."


class FakeClient:
    def __init__(self, text="", error=None):
        self.text, self.error, self.calls = text, error, []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=self.text)],
            usage=SimpleNamespace(input_tokens=120, output_tokens=60),
        )


def buy_decision():
    evidence = make_evidence()
    decision = decide(evidence, now=NOW)
    decision["report"] = build_report(decision, evidence)
    decision["report_text"] = render_text(decision["report"])
    return decision


def buy_answer():
    return {"kind": "analysis", "instrument": "EURUSD", "decision": buy_decision(), "timeframe_note": None}


class ValidationTests(SimpleTestCase):
    SOURCE = "BUY EURUSD on 1h. Evidence score 1.00 (high). Entry about 100.0, stop 97.75, target 104.5."

    def test_accepts_rewording_with_the_same_numbers(self):
        text = ("Setup is a BUY on EURUSD at the 1h timeframe, score 1.00. Enter near 100.0 with the stop "
                "at 97.75 and the target at 104.5.")
        self.assertIsNone(check_output(text, self.SOURCE))

    def test_rejects_an_invented_number(self):
        self.assertIn("90.12", check_output("BUY with the stop at 90.12.", self.SOURCE))

    def test_rounding_is_allowed_but_wrong_values_are_not(self):
        source = "Evidence score 0.5238."
        self.assertIsNone(check_output("The score is about 0.52.", source))
        self.assertIsNotNone(check_output("The score is about 0.53.", source))

    def test_small_counts_are_allowed(self):
        self.assertIsNone(check_output("2 of 4 timeframes agree.", "No numbers here."))

    def test_action_words_must_come_from_the_analysis(self):
        source = "HOLD EURUSD on 1h."
        self.assertIn("BUY", check_output("You should BUY now.", source))
        self.assertIsNone(check_output("Hold off for now. HOLD stays.", source))

    def test_guarantee_language_is_rejected(self):
        self.assertIsNotNone(check_output("This is a guaranteed winner.", self.SOURCE))
        self.assertIsNone(check_output("There is no guarantee of profit.", self.SOURCE))

    def test_empty_or_huge_answers_are_rejected(self):
        self.assertIsNotNone(check_output("", self.SOURCE))
        self.assertIsNotNone(check_output("x" * 2600, self.SOURCE))


class ClaudeResponderTests(TestCase):
    @override_settings(CHATBOT={"RESPONDER": "claude", "CLAUDE_MODEL": "test-model"})
    def test_valid_rewording_is_used_and_logged(self):
        client = FakeClient(GOOD_TEXT)
        responder = ClaudeResponder(client=client)
        result = responder.render(buy_answer(), question="Analyse EURUSD")
        self.assertEqual(result, GOOD_TEXT)
        self.assertEqual(responder.info["responder"], "claude")
        call = LlmCall.objects.get()
        self.assertEqual((call.outcome, call.input_tokens, call.output_tokens), ("ok", 120, 60))
        sent = client.calls[0]
        self.assertEqual(sent["model"], "test-model")
        self.assertIn("<facts>", sent["messages"][0]["content"])
        self.assertIn("Analyse EURUSD", sent["messages"][0]["content"])
        self.assertIn("Never add, change, or invent any number", sent["system"])

    def test_invented_number_falls_back_to_the_rule_text(self):
        responder = ClaudeResponder(client=FakeClient("BUY EURUSD with the stop at 90.12."))
        answer = buy_answer()
        self.assertEqual(responder.render(answer), RuleBasedResponder().render(answer))
        self.assertIn("rejected", responder.info["fallback"])
        self.assertEqual(LlmCall.objects.get().outcome, "rejected")

    def test_api_errors_fall_back(self):
        responder = ClaudeResponder(client=FakeClient(error=RuntimeError("boom")))
        answer = buy_answer()
        self.assertEqual(responder.render(answer), RuleBasedResponder().render(answer))
        self.assertIn("unavailable", responder.info["fallback"])
        call = LlmCall.objects.get()
        self.assertEqual((call.outcome, call.detail), ("error", "RuntimeError"))

    def test_static_answers_never_call_the_api(self):
        client = FakeClient(GOOD_TEXT)
        responder = ClaudeResponder(client=client)
        self.assertEqual(responder.render({"kind": "help", "unknown": False}), HELP_TEXT)
        self.assertEqual(client.calls, [])
        self.assertEqual(LlmCall.objects.count(), 0)

    def test_missing_api_key_falls_back(self):
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            responder = ClaudeResponder()
            result = responder.render(buy_answer())
        self.assertEqual(result, RuleBasedResponder().render(buy_answer()))
        self.assertIn("ANTHROPIC_API_KEY", responder.info["fallback"])
        self.assertEqual(LlmCall.objects.count(), 0)

    @override_settings(CHATBOT={"RESPONDER": "claude", "DAILY_LLM_CALL_LIMIT": 1})
    def test_daily_limit_stops_further_calls(self):
        user = get_user_model().objects.create_user("tester", "t@example.com", "a-long-test-password-1")
        client = FakeClient(GOOD_TEXT)
        responder = ClaudeResponder(client=client)
        self.assertEqual(responder.render(buy_answer(), user=user), GOOD_TEXT)
        responder.render(buy_answer(), user=user)
        self.assertIn("daily", responder.info["fallback"])
        self.assertEqual(len(client.calls), 1)

    def test_followup_uses_the_report_as_the_only_facts(self):
        answer = {"kind": "followup", "instrument": "EURUSD", "question": "what invalidates this?",
                  "decision": buy_decision()}
        client = FakeClient("It is invalidated if price closes beyond 97.75.")
        responder = ClaudeResponder(client=client)
        result = responder.render(answer, question="what invalidates this?")
        self.assertEqual(result, "It is invalidated if price closes beyond 97.75.")
        content = client.calls[0]["messages"][0]["content"]
        self.assertIn("what invalidates this?", content)
        self.assertIn("Invalidated by", content)


@override_settings(MARKET_DATA=MOCK_ONLY, CHATBOT={"RESPONDER": "rule"})
class ClaudeChatIntegrationTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user("tester", "tester@example.com", "a-long-test-password-1")
        Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")
        self.client.force_login(user)

    def say(self, text, conversation_id=None):
        return self.client.post("/api/chat/message/", {"text": text, "conversation_id": conversation_id},
                                content_type="application/json")

    def test_reply_records_that_claude_wrote_it(self):
        fake = FakeClient("For EURUSD, risking 100.00 USD means about 33,333.33 units (0.33 standard lots).")
        with patch("ai_chatbot.service.get_responder", return_value=ClaudeResponder(client=fake)):
            body = self.say("Position size for EURUSD balance 10000 risk 1% entry 1.0850 stop 1.0820").json()
        self.assertEqual(body["reply"]["content"], fake.text)
        self.assertEqual(body["reply"]["data"]["responder"], "claude")

    def test_unknown_text_after_a_decision_becomes_a_followup(self):
        fake = FakeClient("NO TRADE EURUSD on 1h: sample data cannot support a decision.")
        with patch("ai_chatbot.service.get_responder", return_value=ClaudeResponder(client=fake)):
            first = self.say("Analyse EURUSD").json()
            second = self.say("what would make this tradeable?", first["conversation_id"]).json()
        self.assertEqual(second["reply"]["intent"], "unknown")
        self.assertEqual(second["reply"]["data"]["kind"], "followup")
        self.assertIn("what would make this tradeable?", fake.calls[-1]["messages"][0]["content"])