from django.test import TestCase

# Create your tests here.
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone as dj_timezone

from ai_chatbot.models import Conversation, Message
from ai_chatbot.parser import parse
from central_intelligence.models import Decision
from market_data.models import Instrument
from technical_analysis.tests import MOCK_ONLY

from .language import parse_time_window, topic_words
from .models import ConversationSummary, MemoryNote
from .retrieval import notes_for, recent_conversations, search_messages, usage_stats
from .services import NoteError, add_note, classify_note, delete_note, refresh_summary

UTC = timezone.utc
THURSDAY = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)
CATALOG = [("EURUSD", "Euro / US Dollar", "forex"), ("XAUUSD", "Gold", "commodities"),
           ("BTCUSD", "Bitcoin", "crypto")]


def make_user(name="tester"):
    return get_user_model().objects.create_user(name, f"{name}@example.com", "a-long-test-password-1")


class LanguageTests(SimpleTestCase):
    def test_last_week_window(self):
        window = parse_time_window("what did we discuss last week", THURSDAY)
        self.assertEqual(window["start"], datetime(2026, 11, 16, tzinfo=UTC))
        self.assertEqual(window["end"], datetime(2026, 11, 23, tzinfo=UTC))
        self.assertIn("Mon 16 Nov to Sun 22 Nov", window["label"])

    def test_yesterday_today_and_this_week(self):
        self.assertEqual(parse_time_window("yesterday", THURSDAY)["start"], datetime(2026, 11, 25, tzinfo=UTC))
        self.assertEqual(parse_time_window("today", THURSDAY)["end"], datetime(2026, 11, 27, tzinfo=UTC))
        self.assertEqual(parse_time_window("this week", THURSDAY)["start"], datetime(2026, 11, 23, tzinfo=UTC))

    def test_last_month_and_last_n_days(self):
        month = parse_time_window("last month", THURSDAY)
        self.assertEqual((month["start"], month["end"]),
                         (datetime(2026, 10, 1, tzinfo=UTC), datetime(2026, 11, 1, tzinfo=UTC)))
        self.assertIn("October 2026", month["label"])
        days = parse_time_window("in the last 3 days", THURSDAY)
        self.assertEqual(days["start"], THURSDAY - timedelta(days=3))

    def test_no_window(self):
        self.assertIsNone(parse_time_window("analyse eurusd", THURSDAY))

    def test_topic_words(self):
        self.assertEqual(topic_words("what did we discuss about breakouts and strategy last week"),
                         ["breakouts", "strategy"])


class ParserMemoryTests(SimpleTestCase):
    def p(self, text):
        return parse(text, CATALOG, now=THURSDAY)

    def test_remember(self):
        parsed = self.p("Remember that I prefer swing trading EUR/USD on the 4h")
        self.assertEqual(parsed.intent, "remember")
        self.assertEqual(parsed.note_text, "I prefer swing trading EUR/USD on the 4h")
        self.assertEqual(parsed.instruments, ["EURUSD"])
        self.assertEqual(self.p("Note: avoid trading during news").intent, "remember")

    def test_forget_and_show(self):
        forget = self.p("forget note 3")
        self.assertEqual((forget.intent, forget.note_id), ("forget", 3))
        self.assertEqual(self.p("What do you remember about me?").intent, "memory_show")
        self.assertEqual(self.p("show my notes").intent, "memory_show")

    def test_recall_and_continue(self):
        recall = self.p("What did we discuss about gold last week?")
        self.assertEqual((recall.intent, recall.instruments, recall.continue_requested),
                         ("memory_recall", ["XAUUSD"], False))
        self.assertIn("last week", recall.window["label"])
        cont = self.p("Continue with EUR/USD from last week")
        self.assertEqual((cont.intent, cont.instruments, cont.continue_requested),
                         ("memory_recall", ["EURUSD"], True))
        self.assertEqual(self.p("What did we discuss about breakouts").topic_words, ["breakouts"])

    def test_what_do_you_know_about_an_instrument_is_a_recall(self):
        parsed = self.p("what do you remember about EUR/USD")
        self.assertEqual((parsed.intent, parsed.instruments), ("memory_recall", ["EURUSD"]))

    def test_the_word_notes_alone_is_not_a_command(self):
        self.assertNotEqual(self.p("notes please").intent, "remember")
        self.assertEqual(self.p("notes please").note_text, None)


class ServiceTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def test_classify_note(self):
        self.assertEqual(classify_note("I prefer swing trading EUR/USD on the 4h"), "strategy")
        self.assertEqual(classify_note("Never trade on Friday afternoons"), "preference")
        self.assertEqual(classify_note("The ECB meets on Thursday"), "note")

    def test_add_note_validation_and_limit(self):
        with self.assertRaises(NoteError):
            add_note(self.user, "   ")
        with self.assertRaises(NoteError):
            add_note(self.user, "x" * 501)
        with patch("ai_memory.services.MAX_NOTES", 2):
            add_note(self.user, "one")
            add_note(self.user, "two")
            with self.assertRaises(NoteError):
                add_note(self.user, "three")

    def test_delete_note_is_owner_only(self):
        note = add_note(self.user, "mine")
        with self.assertRaises(NoteError):
            delete_note(make_user("other"), note.id)
        delete_note(self.user, note.id)
        self.assertEqual(MemoryNote.objects.count(), 0)

    def test_refresh_summary(self):
        eur = Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")
        decision = Decision.objects.create(user=self.user, instrument=eur, trade_timeframe="1h",
                                           action="HOLD", payload={})
        conversation = Conversation.objects.create(user=self.user, title="t")
        Message.objects.create(conversation=conversation, role="user", content="Analyse EURUSD")
        for data in (
            {"kind": "analysis", "instrument": "EURUSD", "decision_id": decision.id},
            {"kind": "explain", "instrument": "EURUSD", "decision_id": decision.id},
            {"kind": "compare", "instrument": "XAUUSD", "instruments": ["XAUUSD", "XAGUSD"]},
        ):
            Message.objects.create(conversation=conversation, role="assistant", content="x", data=data)

        refresh_summary(conversation)
        summary = ConversationSummary.objects.get(conversation=conversation)
        self.assertEqual(summary.summary,
                         "Analysed EURUSD on 1h (HOLD); asked why for EURUSD; compared XAUUSD and XAGUSD.")
        self.assertEqual(summary.instruments, ["EURUSD", "XAUUSD", "XAGUSD"])
        self.assertEqual(summary.decision_ids, [decision.id])
        self.assertEqual(summary.message_count, 4)


class RetrievalTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def test_notes_for_includes_general_and_instrument_notes(self):
        add_note(self.user, "I avoid trading during news")
        add_note(self.user, "EUR note", instrument="EURUSD")
        add_note(self.user, "Gold note", instrument="XAUUSD")
        texts = [n["text"] for n in notes_for(self.user, "EURUSD")]
        self.assertEqual(sorted(texts), ["EUR note", "I avoid trading during news"])

    def test_recent_conversations_filters(self):
        def summary(title, instruments, when):
            conversation = Conversation.objects.create(user=self.user, title=title)
            ConversationSummary.objects.create(conversation=conversation, user=self.user, summary=title,
                                               instruments=instruments, last_message_at=when)

        summary("old gold", ["XAUUSD"], THURSDAY - timedelta(days=10))
        summary("recent gold", ["XAUUSD"], THURSDAY - timedelta(days=1))
        summary("recent euro", ["EURUSD"], THURSDAY - timedelta(days=1))
        window = {"start": THURSDAY - timedelta(days=3), "end": THURSDAY + timedelta(days=1)}
        self.assertEqual([c["summary"] for c in recent_conversations(self.user, window, "XAUUSD")], ["recent gold"])
        self.assertEqual(len(recent_conversations(self.user, None, "XAUUSD")), 2)

    def test_search_messages_uses_stemming(self):
        conversation = Conversation.objects.create(user=self.user, title="t")
        Message.objects.create(conversation=conversation, role="user", content="My strategy is to buy dips")
        Message.objects.create(conversation=conversation, role="user", content="Hello there")
        found = search_messages(self.user, ["strategies"])
        self.assertEqual([m["text"] for m in found], ["My strategy is to buy dips"])
        self.assertEqual(search_messages(make_user("other"), ["strategies"]), [])

    def test_usage_stats(self):
        eur = Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")
        btc = Instrument.objects.create(symbol="BTCUSD", name="Bitcoin", market="crypto")
        for instrument, timeframe in ((eur, "1h"), (eur, "1h"), (btc, "4h")):
            Decision.objects.create(user=self.user, instrument=instrument, trade_timeframe=timeframe,
                                    action="HOLD", payload={})
        stats = usage_stats(self.user)
        self.assertEqual(stats["total_decisions"], 3)
        self.assertEqual(stats["top_instruments"], [("EURUSD", 2), ("BTCUSD", 1)])
        self.assertEqual(stats["top_timeframes"], [("1h", 2), ("4h", 1)])


@override_settings(MARKET_DATA=MOCK_ONLY, CHATBOT={"RESPONDER": "rule"})
class MemoryChatTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user()
        self.eur = Instrument.objects.create(symbol="EURUSD", name="Euro / US Dollar", market="forex")
        Instrument.objects.create(symbol="XAUUSD", name="Gold", market="commodities")
        self.client.force_login(self.user)

    def say(self, text, conversation_id=None):
        return self.client.post("/api/chat/message/", {"text": text, "conversation_id": conversation_id},
                                content_type="application/json").json()["reply"]["content"]

    @staticmethod
    def last_week():
        now = dj_timezone.now()
        monday = (now - timedelta(days=now.weekday())).replace(hour=12, minute=0, second=0, microsecond=0)
        return monday - timedelta(days=3)  # a Friday of the previous calendar week

    def test_remember_and_show(self):
        reply = self.say("Remember that I prefer swing trading EUR/USD on the 4h")
        self.assertIn("Saved note #", reply)
        note = MemoryNote.objects.get()
        self.assertEqual((note.kind, note.instrument), ("strategy", "EURUSD"))
        shown = self.say("What do you remember?")
        self.assertIn("I prefer swing trading EUR/USD on the 4h", shown)
        self.assertIn("Decisions so far: 0", shown)

    def test_forget(self):
        self.say("Remember that I avoid news days")
        note = MemoryNote.objects.get()
        self.assertIn("Deleted note", self.say(f"Forget note {note.id}"))
        self.assertEqual(MemoryNote.objects.count(), 0)
        self.assertIn("could not find", self.say("forget note 9999"))

    def test_notes_appear_in_analysis_but_never_enter_the_decision(self):
        self.say("Remember that I prefer swing trading EUR/USD on the 4h")
        reply = self.say("Analyse EURUSD")
        self.assertIn("Your notes on EURUSD", reply)
        decision = Decision.objects.get()
        self.assertEqual(decision.action, "NO TRADE")  # mock data is sample data
        self.assertNotIn("notes", decision.payload)

    def test_recall_lists_history_for_the_window(self):
        when = self.last_week()
        for title, summary_text, at in (("gold last week", "Analysed XAUUSD on 1h (HOLD).", when),
                                        ("gold today", "Compared XAUUSD and XAGUSD.", dj_timezone.now())):
            conversation = Conversation.objects.create(user=self.user, title=title)
            ConversationSummary.objects.create(conversation=conversation, user=self.user, summary=summary_text,
                                               instruments=["XAUUSD"], last_message_at=at)
        reply = self.say("What did we discuss about gold last week?")
        self.assertIn("Analysed XAUUSD on 1h (HOLD).", reply)
        self.assertNotIn("Compared XAUUSD and XAGUSD.", reply)

    def test_continue_compares_then_and_now(self):
        old = Decision.objects.create(user=self.user, instrument=self.eur, trade_timeframe="1h", action="BUY",
                                      evidence_score=0.8, payload={"price": 1.085})
        Decision.objects.filter(pk=old.pk).update(created_at=self.last_week())
        reply = self.say("Continue with EURUSD from last week")
        self.assertIn("Then vs now: BUY (", reply)
        self.assertIn("-> NO TRADE", reply)
        self.assertIn("Price then 1.085", reply)
        self.assertEqual(Decision.objects.count(), 2)  # the fresh analysis was saved too

    def test_recall_with_nothing_found(self):
        self.assertIn("I found nothing", self.say("What did we discuss about silver last week?"))


class NotesApiTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def test_crud(self):
        created = self.client.post("/api/memory/notes/", {"text": "Avoid Friday afternoons"},
                                   content_type="application/json")
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()["kind"], "preference")
        listing = self.client.get("/api/memory/notes/").json()
        self.assertEqual(len(listing["notes"]), 1)
        note_id = listing["notes"][0]["id"]
        self.assertEqual(self.client.delete(f"/api/memory/notes/{note_id}/").status_code, 204)
        self.assertEqual(self.client.get("/api/memory/notes/").json()["notes"], [])

    def test_validation_and_ownership(self):
        self.assertEqual(self.client.post("/api/memory/notes/", {"text": " "},
                                          content_type="application/json").status_code, 400)
        self.assertEqual(self.client.post("/api/memory/notes/", {"text": "x" * 501},
                                          content_type="application/json").status_code, 400)
        foreign = add_note(make_user("other"), "private")
        self.assertEqual(self.client.delete(f"/api/memory/notes/{foreign.id}/").status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get("/api/memory/notes/").status_code, 403)


class RebuildCommandTests(TestCase):
    def test_rebuild_memory_creates_summaries(self):
        user = make_user()
        conversation = Conversation.objects.create(user=user, title="old chat")
        Message.objects.create(conversation=conversation, role="user", content="hello")
        Message.objects.create(conversation=conversation, role="assistant", content="hi", data={"kind": "help"})
        call_command("rebuild_memory")
        self.assertEqual(ConversationSummary.objects.get(conversation=conversation).summary, "General chat.")