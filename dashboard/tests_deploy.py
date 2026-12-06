import os
import re
import tempfile
import time
from io import StringIO
from pathlib import Path
from unittest import mock
from django.core.checks import Error
from cryptography.fernet import Fernet
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.shortcuts import resolve_url
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings

from accounts.audit import client_ip
from config.prodcheck import production_problems
from dashboard import preflight, status
from dashboard.tasks import heartbeat_task

User = get_user_model()
GOOD_KEY = "x" * 64
TRUSTED = {**settings.SECURITY, "TRUST_PROXY_HEADERS": True}
UNTRUSTED = {**settings.SECURITY, "TRUST_PROXY_HEADERS": False}


def make_user(name="trader"):
    return User.objects.create_user(username=name, email=f"{name}@example.com", password="correct-horse-battery-1")


def level(items, item_id):
    return next(i["level"] for i in items if i["id"] == item_id)


class HealthTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_live_is_public(self):
        resp = Client().get("/health/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"status": "ok"})

    def test_ready_reports_ok(self):
        resp = Client().get("/health/ready/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["checks"], {"database": True, "cache": True})

    def test_ready_returns_503_when_database_is_down(self):
        with mock.patch("dashboard.health.check_database", return_value=False):
            resp = Client().get("/health/ready/")
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json()["status"], "degraded")

    def test_ready_exposes_no_extra_details(self):
        data = Client().get("/health/ready/").json()
        self.assertEqual(set(data), {"status", "checks"})
        self.assertEqual(set(data["checks"]), {"database", "cache"})

    def test_health_is_exempt_from_https_redirect(self):
        with override_settings(SECURE_SSL_REDIRECT=True, SECURE_REDIRECT_EXEMPT=[r"^health/"]):
            self.assertEqual(Client().get("/health/").status_code, 200)
            self.assertEqual(Client().get(resolve_url(settings.LOGIN_URL)).status_code, 301)


class ClientIpTests(SimpleTestCase):
    def request(self, forwarded=None):
        extra = {"REMOTE_ADDR": "10.0.0.2"}
        if forwarded is not None:
            extra["HTTP_X_FORWARDED_FOR"] = forwarded
        return RequestFactory().get("/", **extra)

    @override_settings(SECURITY=UNTRUSTED)
    def test_ignores_forwarded_header_by_default(self):
        self.assertEqual(client_ip(self.request("1.2.3.4")), "10.0.0.2")

    @override_settings(SECURITY=TRUSTED)
    def test_uses_last_hop_when_proxy_is_trusted(self):
        self.assertEqual(client_ip(self.request("1.2.3.4")), "1.2.3.4")

    @override_settings(SECURITY=TRUSTED)
    def test_spoofed_leading_entries_are_ignored(self):
        self.assertEqual(client_ip(self.request("9.9.9.9, 5.6.7.8")), "5.6.7.8")

    @override_settings(SECURITY=TRUSTED)
    def test_garbage_header_falls_back_to_remote_addr(self):
        self.assertEqual(client_ip(self.request("not-an-ip")), "10.0.0.2")


class ProdCheckTests(SimpleTestCase):
    def test_sound_configuration_has_no_problems(self):
        self.assertEqual(production_problems(GOOD_KEY, ["qtx.example.com"], ["k"]), [])

    def test_weak_or_default_secret_key_flagged(self):
        self.assertTrue(production_problems("short", ["a.com"], ["k"]))
        self.assertTrue(production_problems("django-insecure-" + "x" * 60, ["a.com"], ["k"]))

    def test_wildcard_hosts_and_missing_key_flagged(self):
        problems = production_problems(GOOD_KEY, ["*"], [])
        self.assertEqual(len(problems), 2)


class StatusTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_status_requires_login(self):
        self.assertIn(Client().get("/api/system/status/").status_code, (401, 403))

    def test_status_shape(self):
        self.client.force_login(make_user())
        data = self.client.get("/api/system/status/").json()
        self.assertIn(data["overall"], ("ok", "warn", "fail"))
        self.assertEqual({c["id"] for c in data["checks"]}, {"database", "cache", "worker", "backups", "disk"})
        self.assertIn("broker_orders_enabled", data["flags"])

    def test_worker_ok_with_fresh_heartbeat(self):
        cache.set("worker_heartbeat", time.time())
        self.assertEqual(level(status.system_status()["checks"], "worker"), "ok")

    def test_worker_warns_without_heartbeat(self):
        self.assertEqual(level(status.system_status()["checks"], "worker"), "warn")

    def test_worker_warns_when_heartbeat_is_stale(self):
        cache.set("worker_heartbeat", time.time() - 1000)
        self.assertEqual(level(status.system_status()["checks"], "worker"), "warn")

    def test_backups_not_configured_when_folder_missing(self):
        with override_settings(BACKUP_DIR=Path(tempfile.gettempdir()) / "qtx-does-not-exist"):
            self.assertEqual(level(status.system_status()["checks"], "backups"), "warn")

    def test_backups_ok_when_recent(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "qtx-20260101T000000Z.dump").write_bytes(b"x")
            with override_settings(BACKUP_DIR=Path(tmp)):
                self.assertEqual(level(status.system_status()["checks"], "backups"), "ok")

    def test_backups_warn_when_old(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "qtx-20260101T000000Z.dump"
            path.write_bytes(b"x")
            old = time.time() - 3 * 86400
            os.utime(path, (old, old))
            with override_settings(BACKUP_DIR=Path(tmp)):
                self.assertEqual(level(status.system_status()["checks"], "backups"), "warn")

    def test_database_failure_makes_overall_fail(self):
        with mock.patch("dashboard.status.check_database", return_value=False):
            self.assertEqual(status.system_status()["overall"], "fail")


class HeartbeatTests(TestCase):
    def test_task_records_time(self):
        cache.clear()
        heartbeat_task()
        self.assertLess(time.time() - cache.get("worker_heartbeat"), 5)


@override_settings(SECRET_KEY=GOOD_KEY, ALLOWED_HOSTS=["qtx.example.com", "testserver"],
                   FIELD_ENCRYPTION_KEYS=[Fernet.generate_key().decode()])
class PreflightTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_sound_configuration_has_no_failures(self):
        rows = preflight.collect()
        self.assertEqual([r for r in rows if r[0] == "FAIL"], [])
        out = StringIO()
        call_command("preflight", stdout=out)
        self.assertIn("[PASS] Database", out.getvalue())

    def test_weak_secret_key_fails_the_command(self):
        with override_settings(SECRET_KEY="short"):
            with self.assertRaises(CommandError):
                call_command("preflight", stdout=StringIO())

    def test_user_without_2fa_is_warned_about(self):
        make_user()
        rows = preflight.collect()
        self.assertTrue(any(r[0] == "WARN" and r[1] == "Two-factor authentication" for r in rows))
    def test_a_development_mail_backend_is_only_a_warning(self):
        with mock.patch("dashboard.preflight.run_checks", return_value=[Error("dev mailer", id="mail.E001")]):
            rows = preflight.collect()
        self.assertIn(("WARN", "Django deploy checks", "mail.E001"), rows)
        self.assertEqual([r for r in rows if r[0] == "FAIL"], [])

class DeployFileTests(SimpleTestCase):
    root = Path(settings.BASE_DIR)
    
    def read(self, name):
        path = self.root / name
        if not path.exists() or not path.read_text(encoding="utf-8").strip():
            self.skipTest(f"{name} has not been created yet")
        return path.read_text(encoding="utf-8")
    
    def test_compose_publishes_no_database_or_redis_ports(self):
        text = self.read("docker-compose.prod.yml")
        self.assertIsNone(re.search(r"\b5432:", text))
        self.assertIsNone(re.search(r"\b6379:", text))
        self.assertIn("no-new-privileges", text)

    def test_gitignore_protects_secrets_and_backups(self):
        text = self.read(".gitignore")
        self.assertIn(".env.prod", text)
        self.assertIn("backups/", text)

    def test_container_does_not_run_as_root(self):
        self.assertRegex(self.read("Dockerfile"), r"(?m)^USER qtx$")

    def test_dockerignore_keeps_secrets_out_of_the_image(self):
        text = self.read(".dockerignore")
        self.assertIn(".env*", text)
        self.assertIn("data/", text)

   