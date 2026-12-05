from datetime import date, datetime, time, timezone

from django.test import SimpleTestCase

from . import sessions

UTC = timezone.utc


def at(year, month, day, hour=0, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


class SessionTests(SimpleTestCase):
    def test_nyse_holidays_2026(self):
        holidays = sessions.nyse_holidays(2026)
        expected = {
            date(2026, 1, 1): "New Year", date(2026, 1, 19): "Martin Luther King",
            date(2026, 2, 16): "Presidents", date(2026, 4, 3): "Good Friday",
            date(2026, 5, 25): "Memorial", date(2026, 6, 19): "Juneteenth",
            date(2026, 7, 3): "Independence", date(2026, 9, 7): "Labor",
            date(2026, 11, 26): "Thanksgiving", date(2026, 12, 25): "Christmas",
        }
        for day, name in expected.items():
            self.assertIn(day, holidays)
            self.assertIn(name, holidays[day])
        self.assertEqual(len(holidays), 10)

    def test_observed_holiday_rules(self):
        self.assertIn("observed", sessions.nyse_holidays(2026)[date(2026, 7, 3)])
        self.assertIn(date(2027, 12, 24), sessions.nyse_holidays(2027))      # Dec 25 is a Saturday
        self.assertNotIn(date(2027, 12, 31), sessions.nyse_holidays(2028))   # Jan 1 on a Saturday is not observed

    def test_us_equity_regular_day(self):
        self.assertEqual(sessions.us_equity_status(at(2026, 1, 6, 15, 0))["state"], "open")
        self.assertEqual(sessions.us_equity_status(at(2026, 1, 6, 15, 0))["minutes_since_open"], 30)
        self.assertEqual(sessions.us_equity_status(at(2026, 1, 6, 13, 0))["state"], "pre_market")
        self.assertEqual(sessions.us_equity_status(at(2026, 1, 6, 22, 0))["state"], "after_hours")
        self.assertEqual(sessions.us_equity_status(at(2026, 1, 7, 3, 0))["state"], "closed")
        weekend = sessions.us_equity_status(at(2026, 1, 10, 16, 0))
        self.assertEqual((weekend["state"], weekend["reason"]), ("closed", "weekend"))

    def test_thanksgiving_and_early_close(self):
        closed = sessions.us_equity_status(at(2026, 11, 26, 15, 0))
        self.assertEqual(closed["state"], "closed")
        self.assertIn("Thanksgiving", closed["reason"])

        friday_open = sessions.us_equity_status(at(2026, 11, 27, 17, 0))   # 12:00 New York
        self.assertEqual((friday_open["state"], friday_open["early_close"]), ("open", True))
        friday_late = sessions.us_equity_status(at(2026, 11, 27, 18, 30))  # 13:30 New York
        self.assertEqual(friday_late["state"], "after_hours")

    def test_forex_weekly_open_and_close(self):
        self.assertTrue(sessions.forex_status(at(2026, 1, 9, 21, 59))["open"])    # Fri 16:59 NY
        self.assertFalse(sessions.forex_status(at(2026, 1, 9, 22, 1))["open"])    # Fri 17:01 NY
        self.assertFalse(sessions.forex_status(at(2026, 1, 10, 12, 0))["open"])   # Saturday
        self.assertFalse(sessions.forex_status(at(2026, 1, 11, 21, 59))["open"])  # Sun 16:59 NY
        self.assertTrue(sessions.forex_status(at(2026, 1, 11, 22, 1))["open"])    # Sun 17:01 NY

    def test_forex_sessions_and_overlap(self):
        active = sessions.forex_sessions(at(2026, 1, 6, 14, 0))
        self.assertEqual(set(active), {"london", "new_york"})
        asia = sessions.forex_sessions(at(2026, 1, 6, 2, 0))
        self.assertEqual(set(asia), {"sydney", "tokyo"})

    def test_cme_globex_status(self):
        self.assertTrue(sessions.cme_globex_status(at(2026, 1, 7, 21, 30))["open"])
        daily = sessions.cme_globex_status(at(2026, 1, 7, 22, 30))
        self.assertFalse(daily["open"])
        self.assertIn("maintenance", daily["reason"])
        self.assertFalse(sessions.cme_globex_status(at(2026, 1, 9, 22, 30))["open"])   # Friday evening
        self.assertFalse(sessions.cme_globex_status(at(2026, 1, 11, 22, 30))["open"])  # Sun 17:30 NY
        self.assertTrue(sessions.cme_globex_status(at(2026, 1, 11, 23, 30))["open"])   # Sun 18:30 NY

    def test_jobs_report_window(self):
        self.assertTrue(sessions.us_jobs_report_window(at(2026, 1, 2, 13, 0)))   # first Friday, 08:00 NY
        self.assertFalse(sessions.us_jobs_report_window(at(2026, 1, 2, 16, 0)))
        self.assertFalse(sessions.us_jobs_report_window(at(2026, 1, 9, 13, 30)))  # second Friday

    def test_eia_windows(self):
        self.assertTrue(sessions.eia_report_window(at(2026, 1, 7, 15, 45), "crude"))   # Wed 10:45 NY
        self.assertFalse(sessions.eia_report_window(at(2026, 1, 8, 15, 45), "crude"))  # Thursday
        self.assertTrue(sessions.eia_report_window(at(2026, 1, 8, 15, 30), "natgas"))  # Thu 10:30 NY

    def test_cash_sessions_london_and_berlin(self):
        london = (sessions.LONDON, time(8, 0), time(16, 30))
        berlin = (sessions.BERLIN, time(9, 0), time(17, 30))
        self.assertEqual(sessions.weekday_session_status(at(2026, 1, 6, 10, 0), *london)["state"], "open")
        self.assertEqual(sessions.weekday_session_status(at(2026, 1, 6, 17, 0), *london)["state"], "closed")
        self.assertEqual(sessions.weekday_session_status(at(2026, 1, 6, 8, 30), *berlin)["state"], "open")
        self.assertEqual(sessions.weekday_session_status(at(2026, 1, 6, 7, 30), *berlin)["state"], "closed")