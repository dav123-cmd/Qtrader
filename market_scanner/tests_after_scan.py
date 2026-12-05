from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from market_scanner import scan
from market_scanner.models import ScanRun
from market_scanner.scan import SkipInstrument

User = get_user_model()


def skip_all(instrument, now):
    raise SkipInstrument("test")


class AfterScanTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_instruments", stdout=StringIO())

    def setUp(self):
        self.user = User.objects.create_user(username="trader", email="t@example.com",
                                             password="correct-horse-battery-1")

    def test_a_successful_scan_runs_post_scan_processing(self):
        with mock.patch("market_scanner.scan._after_scan") as after:
            run = scan.run_scan(user=self.user, screener=skip_all, analyser=lambda *a: None, sleep=0)
        self.assertEqual(run.status, ScanRun.Status.COMPLETED)
        after.assert_called_once_with(run)

    def test_a_failed_scan_does_not_run_post_scan_processing(self):
        with mock.patch("market_scanner.scan._after_scan") as after, \
                mock.patch("market_scanner.scan.alert_scan_failed"), \
                mock.patch("market_scanner.scan._analyse_top", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                scan.run_scan(user=self.user, screener=skip_all, analyser=lambda *a: None, sleep=0)
        after.assert_not_called()

    def test_one_failing_step_does_not_block_the_others(self):
        run = ScanRun.objects.create(user=self.user, status="completed", finished_at=timezone.now())
        with mock.patch.object(scan, "register_signals", side_effect=RuntimeError("x")), \
                mock.patch.object(scan, "generate_scan_alerts") as alerts, \
                mock.patch.object(scan, "propose_from_scan") as propose:
            scan._after_scan(run)
        alerts.assert_called_once_with(run)
        propose.assert_called_once_with(run)