from datetime import timedelta
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from dashboard import integrations_data as idata
from market_data.models import ProviderHealth
from market_data.providers.base import ProviderError, SymbolNotSupported
from market_data.services import MarketDataService
from trade_execution import service as exec_service
from trade_execution.alpaca import BrokerError
from trade_execution.models import BrokerConnection
from trade_execution.tests import FakeBroker

User = get_user_model()
NOW = timezone.now()
JSON = "application/json"
QUOTE = SimpleNamespace(price=1.1, data_type=SimpleNamespace(value="delayed"))


def make_user(name="trader"):
    return User.objects.create_user(username=name, email=f"{name}@example.com", password="correct-horse-battery-1")


def health(**kw):
    base = {"is_healthy": True, "consecutive_failures": 0, "last_success": None, "last_error": "", "last_checked": None}
    return SimpleNamespace(**{**base, **kw})


def providers(mapping):
    return override_settings(MARKET_DATA={**settings.MARKET_DATA, "PROVIDERS": mapping})


class ProviderStatusTests(SimpleTestCase):
    def test_mock_is_reported_as_sample(self):
        self.assertEqual(idata.provider_status("mock", None, NOW)[0], "sample")

    def test_no_health_record_means_untested(self):
        self.assertEqual(idata.provider_status("kraken", None, NOW)[0], "untested")

    def test_recent_success_means_working(self):
        record = health(last_success=NOW - timedelta(minutes=5))
        self.assertEqual(idata.provider_status("kraken", record, NOW)[0], "working")

    def test_old_success_means_idle(self):
        record = health(last_success=NOW - timedelta(hours=9))
        self.assertEqual(idata.provider_status("yahoo", record, NOW)[0], "idle")

    def test_healthy_but_never_succeeded_means_untested(self):
        self.assertEqual(idata.provider_status("yahoo", health(), NOW)[0], "untested")

    def test_one_or_two_failures_mean_degraded(self):
        record = health(is_healthy=False, consecutive_failures=2, last_error="timeout")
        status, detail = idata.provider_status("yahoo", record, NOW)
        self.assertEqual(status, "degraded")
        self.assertIn("timeout", detail)

    def test_three_failures_mean_down(self):
        record = health(is_healthy=False, consecutive_failures=3)
        self.assertEqual(idata.provider_status("yahoo", record, NOW)[0], "down")


class IntegrationsDataTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user()

    def make_conn(self, **kw):
        base = dict(user=self.user, label="demo", last_synced=NOW - timedelta(minutes=2),
                    account={"status": "ACTIVE", "equity": 1000.0})
        base.update(kw)
        return BrokerConnection.objects.create(**base)

    def broker_status(self):
        return idata.broker_rows(self.user, NOW)[0]["status"]

    @providers({"forex": "yahoo", "stocks": "yahoo", "crypto": "kraken"})
    def test_providers_are_grouped_from_settings(self):
        rows = {r["provider"]: r["markets"] for r in idata.provider_rows(NOW)}
        self.assertEqual(rows, {"kraken": ["crypto"], "yahoo": ["forex", "stocks"]})

    @providers({"crypto": "kraken"})
    def test_provider_row_uses_the_health_record(self):
        ProviderHealth.objects.create(provider="kraken", is_healthy=True, last_success=NOW - timedelta(minutes=5))
        row = idata.provider_rows(NOW)[0]
        self.assertEqual((row["status"], row["can_test"]), ("working", True))

    def test_no_connection_is_reported_as_not_configured(self):
        rows = idata.broker_rows(self.user, NOW)
        self.assertEqual((len(rows), rows[0]["status"], rows[0]["can_test"]), (1, "not_configured", False))

    def test_recently_synced_connection_is_working(self):
        self.make_conn()
        self.assertEqual(self.broker_status(), "working")

    def test_old_sync_is_idle(self):
        self.make_conn(last_synced=NOW - timedelta(minutes=40))
        self.assertEqual(self.broker_status(), "idle")

    def test_sync_error_means_down(self):
        self.make_conn(last_error="HTTP 401: unauthorized")
        self.assertEqual(self.broker_status(), "down")

    def test_disabled_connection_is_reported(self):
        self.make_conn(enabled=False)
        self.assertEqual(self.broker_status(), "disabled")

    def test_blocked_account_is_degraded(self):
        self.make_conn(account={"status": "ACTIVE", "trading_blocked": True})
        self.assertEqual(self.broker_status(), "degraded")

    @providers({"crypto": "kraken", "forex": "yahoo"})
    def test_summary_counts_working_rows(self):
        ProviderHealth.objects.create(provider="kraken", is_healthy=True, last_success=NOW - timedelta(minutes=1))
        self.make_conn()
        summary = idata.build_integrations(self.user, NOW)["summary"]
        self.assertEqual(summary["providers"], {"working": 1, "total": 2})
        self.assertEqual(summary["brokers"], {"working": 1, "total": 1})

    def test_other_users_connections_are_not_listed(self):
        BrokerConnection.objects.create(user=make_user("other"), label="theirs")
        self.assertEqual(idata.broker_rows(self.user, NOW)[0]["status"], "not_configured")

    def test_api_requires_login_and_has_shape(self):
        self.assertIn(self.client.get("/api/dashboard/integrations/").status_code, (401, 403))
        self.client.force_login(self.user)
        data = self.client.get("/api/dashboard/integrations/").json()
        for key in ("providers", "brokers", "summary", "other_brokers_note"):
            self.assertIn(key, data)


class IntegrationsTestingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_instruments", stdout=StringIO())

    def setUp(self):
        cache.clear()
        self.user = make_user()

    def test_unknown_target_is_rejected(self):
        with self.assertRaises(ValueError):
            idata.run_test(self.user, "bogus")

    @providers({"forex": "yahoo"})
    def test_provider_test_passes_with_a_quote(self):
        with mock.patch.object(MarketDataService, "get_quote", return_value=QUOTE):
            result = idata.run_test(self.user, "provider:yahoo")
        self.assertTrue(result["ok"])
        self.assertIn("delayed", result["detail"])

    @providers({"crypto": "kraken"})
    def test_provider_test_skips_unsupported_symbols(self):
        with mock.patch.object(MarketDataService, "get_quote", side_effect=[SymbolNotSupported("no"), QUOTE]):
            result = idata.run_test(self.user, "provider:kraken")
        self.assertTrue(result["ok"])

    @providers({"forex": "yahoo"})
    def test_provider_failure_is_reported_without_retrying_every_symbol(self):
        with mock.patch.object(MarketDataService, "get_quote", side_effect=ProviderError("provider down")) as quote:
            result = idata.run_test(self.user, "provider:yahoo")
        self.assertFalse(result["ok"])
        self.assertIn("provider down", result["detail"])
        self.assertEqual(quote.call_count, 1)

    @providers({"forex": "yahoo"})
    def test_provider_with_no_market_fails_cleanly(self):
        result = idata.run_test(self.user, "provider:kraken")
        self.assertFalse(result["ok"])
        self.assertIn("No market uses", result["detail"])

    def test_broker_test_runs_every_check(self):
        with mock.patch("trade_execution.service.build_client", return_value=FakeBroker()):
            conn = exec_service.create_connection(self.user, "demo", "KEYID1234567", "SECRET1234567890")
            result = idata.run_test(self.user, f"broker:{conn.pk}")
        self.assertTrue(result["ok"])
        self.assertEqual([c["name"] for c in result["checks"]],
                         ["Stored credentials", "Account", "Positions", "Orders", "Reconcile"])

    def test_broker_test_stops_at_the_first_failure(self):
        fake = FakeBroker()
        with mock.patch("trade_execution.service.build_client", return_value=fake):
            conn = exec_service.create_connection(self.user, "demo", "KEYID1234567", "SECRET1234567890")
            fake.account = mock.Mock(side_effect=BrokerError("forbidden", 401))
            result = idata.run_test(self.user, f"broker:{conn.pk}")
        self.assertFalse(result["ok"])
        self.assertEqual(result["checks"][-1]["name"], "Account")
        self.assertIn("forbidden", result["detail"])

    def test_broker_test_will_not_touch_another_users_connection(self):
        theirs = BrokerConnection.objects.create(user=make_user("other"), label="theirs")
        result = idata.run_test(self.user, f"broker:{theirs.pk}")
        self.assertFalse(result["ok"])
        self.assertIn("not found", result["detail"])

    @providers({"forex": "yahoo"})
    def test_test_endpoint_returns_json(self):
        self.client.force_login(self.user)
        with mock.patch.object(MarketDataService, "get_quote", return_value=QUOTE):
            resp = self.client.post("/api/dashboard/integrations/test/", {"target": "provider:yahoo"},
                                    content_type=JSON)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["ok"])


class IntegrationsPageTests(TestCase):
    def test_page_renders_with_a_sidebar_link(self):
        self.client.force_login(make_user())
        resp = self.client.get("/integrations/")
        self.assertTemplateUsed(resp, "dashboard/integrations.html")
        self.assertContains(resp, 'href="/integrations/"')


class IntegrationsFileChecks(SimpleTestCase):
    def test_script_calls_both_endpoints(self):
        text = (Path(settings.BASE_DIR) / "static" / "js" / "integrations.js").read_text(encoding="utf-8")
        self.assertIn("/api/dashboard/integrations/", text)
        self.assertIn("/api/dashboard/integrations/test/", text)