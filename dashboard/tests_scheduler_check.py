import time
from io import StringIO

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings


class SchedulerCheckTests(TestCase):
    def setUp(self):
        cache.clear()

    def run_check(self):
        out = StringIO()
        call_command("scheduler_check", "--skip-celery", stdout=out)
        return out.getvalue()

    @override_settings(CELERY_BEAT_SCHEDULE={})
    def test_reports_missing_beat_entries_and_per_process_cache(self):
        text = self.run_check()
        self.assertIn("[FAIL] Beat entry 'heartbeat'", text)
        self.assertIn("[FAIL] Cache backend", text)

    def test_reports_a_fresh_heartbeat(self):
        cache.set("worker_heartbeat", time.time())
        self.assertIn("[PASS] Last heartbeat", self.run_check())