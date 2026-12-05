from django.conf import settings
from django.test import SimpleTestCase, override_settings

from trade_execution.alpaca import AlpacaPaperClient
from trade_execution.tests import FakeResponse, FakeSession, make_intent


class TimeInForceTests(SimpleTestCase):
    def payload(self):
        session = FakeSession(FakeResponse(200, {"id": "x"}))
        AlpacaPaperClient("a", "b", session=session).submit_bracket(make_intent(), "qtx-1")
        return session.calls[0][2]["json"]

    def test_default_keeps_the_stop_and_target_working_until_hit(self):
        self.assertEqual(self.payload()["time_in_force"], "gtc")

    def test_can_be_switched_to_day_from_settings(self):
        with override_settings(BROKERS={**settings.BROKERS, "TIME_IN_FORCE": "day"}):
            self.assertEqual(self.payload()["time_in_force"], "day")