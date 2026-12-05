import time
from io import StringIO
from unittest import mock

import pyotp
from cryptography.fernet import Fernet
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.shortcuts import resolve_url
from django.test import Client, SimpleTestCase, TestCase, override_settings

from accounts import two_factor, vault
from accounts.audit import audit
from accounts.crypto import DecryptionError, decrypt_text, encrypt_text, rotate_token
from accounts.models import StoredSecret, TwoFactorProfile, UserSession
from accounts.throttles import SensitiveThrottle

User = get_user_model()
PASSWORD = "correct-horse-battery-1"
REQUIRE = {**settings.SECURITY, "REQUIRE_2FA": True}
JSON = "application/json"


def make_user(name="trader"):
    return User.objects.create_user(username=name, email=f"{name}@example.com", password=PASSWORD)


def enable_2fa(user):
    """Enable 2FA using a code from two minutes ago so live codes in tests are never replays."""
    t0 = time.time() - 120
    secret = two_factor.begin_setup(user)["secret"]
    codes = two_factor.confirm_setup(user, pyotp.TOTP(secret).at(int(t0)), now=t0)
    return secret, codes


def password_login(client, user):
    return client.post(resolve_url(settings.LOGIN_URL), {"username": user.username, "password": PASSWORD})


class TotpMatchTests(SimpleTestCase):
    secret = pyotp.random_base32()

    def test_current_code_matches(self):
        now = 1_700_000_000
        code = pyotp.TOTP(self.secret).at(now)
        self.assertEqual(two_factor.match_totp(self.secret, code, 0, now), now // 30)

    def test_window_accepts_adjacent_step_and_rejects_far_step(self):
        now = 1_700_000_000
        totp = pyotp.TOTP(self.secret)
        self.assertIsNotNone(two_factor.match_totp(self.secret, totp.at(now + 30), 0, now))
        self.assertIsNone(two_factor.match_totp(self.secret, totp.at(now + 90), 0, now))

    def test_replayed_step_rejected(self):
        now = 1_700_000_000
        code = pyotp.TOTP(self.secret).at(now)
        step = two_factor.match_totp(self.secret, code, 0, now)
        self.assertIsNone(two_factor.match_totp(self.secret, code, step, now))

    def test_bad_format_rejected(self):
        for bad in ("", "12345", "abcdef", None):
            self.assertIsNone(two_factor.match_totp(self.secret, bad, 0, 1_700_000_000))


class CryptoTests(SimpleTestCase):
    def test_roundtrip(self):
        self.assertEqual(decrypt_text(encrypt_text("api-key-123")), "api-key-123")

    def test_ciphertext_hides_plaintext_and_varies(self):
        a, b = encrypt_text("same"), encrypt_text("same")
        self.assertNotIn("same", a)
        self.assertNotEqual(a, b)

    def test_rotation(self):
        old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
        with override_settings(FIELD_ENCRYPTION_KEYS=[old]):
            token = encrypt_text("x")
        with override_settings(FIELD_ENCRYPTION_KEYS=[new, old]):
            self.assertEqual(decrypt_text(token), "x")
            rotated = rotate_token(token)
        with override_settings(FIELD_ENCRYPTION_KEYS=[new]):
            self.assertEqual(decrypt_text(rotated), "x")
            with self.assertRaises(DecryptionError):
                decrypt_text(token)

    def test_missing_key_outside_dev_raises(self):
        with override_settings(FIELD_ENCRYPTION_KEYS=[], SECURITY={**settings.SECURITY, "ALLOW_DEV_KEY": False}):
            with self.assertRaises(ImproperlyConfigured):
                encrypt_text("x")


class ServiceTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user()

    def test_begin_setup_returns_uri_and_stores_encrypted(self):
        data = two_factor.begin_setup(self.user)
        self.assertTrue(data["uri"].startswith("otpauth://totp/"))
        self.assertIn("QUANTUMTRADER", data["uri"])
        stored = TwoFactorProfile.objects.get(user=self.user).pending_secret_encrypted
        self.assertNotIn(data["secret"], stored)

    def test_confirm_wrong_code_does_not_enable(self):
        two_factor.begin_setup(self.user)
        with self.assertRaises(two_factor.TwoFactorError):
            two_factor.confirm_setup(self.user, "000000")
        self.assertFalse(two_factor.is_enabled(self.user))

    def test_confirm_enables_and_hashes_recovery_codes(self):
        _, codes = enable_2fa(self.user)
        profile = TwoFactorProfile.objects.get(user=self.user)
        self.assertTrue(profile.enabled)
        self.assertEqual(len(codes), 10)
        self.assertNotIn(codes[0], str(profile.recovery_hashes))

    def test_totp_works_once_replay_rejected(self):
        secret, _ = enable_2fa(self.user)
        code = pyotp.TOTP(secret).now()
        self.assertEqual(two_factor.verify_login_code(self.user, code), "totp")
        self.assertIsNone(two_factor.verify_login_code(self.user, code))

    def test_recovery_code_single_use(self):
        _, codes = enable_2fa(self.user)
        self.assertEqual(two_factor.verify_login_code(self.user, codes[0]), "recovery")
        self.assertIsNone(two_factor.verify_login_code(self.user, codes[0]))
        self.assertEqual(two_factor.recovery_remaining(self.user), 9)

    def test_recovery_code_formatting_is_forgiving(self):
        _, codes = enable_2fa(self.user)
        sloppy = " " + codes[1].upper().replace("-", "") + " "
        self.assertEqual(two_factor.verify_login_code(self.user, sloppy), "recovery")

    def test_lockout_after_repeated_failures(self):
        secret, _ = enable_2fa(self.user)
        for _ in range(5):
            self.assertIsNone(two_factor.verify_login_code(self.user, "000000"))
        with self.assertRaises(two_factor.TwoFactorLocked):
            two_factor.verify_login_code(self.user, pyotp.TOTP(secret).now())

    def test_disable_needs_password_and_code(self):
        secret, _ = enable_2fa(self.user)
        code = pyotp.TOTP(secret).now()
        with self.assertRaises(two_factor.TwoFactorError):
            two_factor.disable(self.user, "wrong-password", code)
        with self.assertRaises(two_factor.TwoFactorError):
            two_factor.disable(self.user, PASSWORD, "000000")
        two_factor.disable(self.user, PASSWORD, code)
        self.assertFalse(two_factor.is_enabled(self.user))

    def test_regenerate_invalidates_old_codes(self):
        secret, old = enable_2fa(self.user)
        new = two_factor.regenerate_recovery(self.user, pyotp.TOTP(secret).now())
        self.assertIsNone(two_factor.verify_login_code(self.user, old[0]))
        self.assertEqual(two_factor.verify_login_code(self.user, new[0]), "recovery")


class LoginFlowTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user()

    def test_user_without_2fa_logs_in(self):
        password_login(self.client, self.user)
        self.assertIn("_auth_user_id", self.client.session)

    def test_user_with_2fa_waits_at_verify(self):
        enable_2fa(self.user)
        resp = password_login(self.client, self.user)
        self.assertRedirects(resp, "/accounts/verify/", fetch_redirect_response=False)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_correct_code_completes_login(self):
        secret, _ = enable_2fa(self.user)
        password_login(self.client, self.user)
        resp = self.client.post("/accounts/verify/", {"code": pyotp.TOTP(secret).now()})
        self.assertEqual(resp.status_code, 302)
        self.assertIn("_auth_user_id", self.client.session)
        self.assertTrue(self.client.session["2fa_ok"])

    def test_wrong_code_stays_logged_out(self):
        enable_2fa(self.user)
        password_login(self.client, self.user)
        resp = self.client.post("/accounts/verify/", {"code": "000000"})
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_pending_login_expires(self):
        secret, _ = enable_2fa(self.user)
        password_login(self.client, self.user)
        session = self.client.session
        pending = session["pending_2fa"]
        pending["at"] -= 400
        session["pending_2fa"] = pending
        session.save()
        resp = self.client.post("/accounts/verify/", {"code": pyotp.TOTP(secret).now()})
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_verify_without_pending_redirects_to_login(self):
        resp = self.client.get("/accounts/verify/")
        self.assertEqual(resp.status_code, 302)

    def test_admin_login_goes_through_normal_login(self):
        resp = self.client.get("/admin/login/")
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp["Location"].startswith(resolve_url(settings.LOGIN_URL)))


@override_settings(SECURITY=REQUIRE)
class MiddlewareTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user()

    def test_html_redirects_to_settings_when_required(self):
        self.client.force_login(self.user)
        resp = self.client.get(resolve_url(settings.LOGIN_REDIRECT_URL))
        self.assertRedirects(resp, "/settings/?required=1", fetch_redirect_response=False)

    def test_api_returns_403_when_required(self):
        self.client.force_login(self.user)
        resp = self.client.get("/api/dashboard/sample-chart/")
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()["code"], "2fa_setup")

    def test_settings_and_security_api_reachable_for_setup(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get("/settings/").status_code, 200)
        self.assertEqual(self.client.get("/api/security/overview/").status_code, 200)

    def test_unverified_2fa_user_is_sent_to_verify(self):
        enable_2fa(self.user)
        self.client.force_login(self.user)
        resp = self.client.get("/settings/")
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp["Location"].startswith("/accounts/verify/"))
        api = self.client.get("/api/dashboard/sample-chart/")
        self.assertEqual(api.status_code, 403)
        self.assertEqual(api.json()["code"], "2fa_verify")

    def test_verified_2fa_user_passes(self):
        enable_2fa(self.user)
        self.client.force_login(self.user)
        session = self.client.session
        session["2fa_ok"] = True
        session.save()
        self.assertEqual(self.client.get("/api/dashboard/sample-chart/").status_code, 200)

    def test_idle_timeout_returns_401(self):
        self.client.force_login(self.user)
        session = self.client.session
        session["last_activity"] = time.time() - 999_999
        session.save()
        resp = self.client.get("/api/security/overview/")
        self.assertEqual(resp.status_code, 401)


class SessionTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user()
        self.client.force_login(self.user)

    def test_tracking_creates_row(self):
        self.client.get("/api/security/overview/")
        self.assertTrue(UserSession.objects.filter(user=self.user).exists())

    def test_list_marks_current_session(self):
        self.client.get("/api/security/overview/")
        results = self.client.get("/api/security/sessions/").json()["results"]
        self.assertEqual([r["current"] for r in results], [True])

    def test_revoke_other_session(self):
        other = Client()
        other.force_login(self.user)
        other.get("/api/security/overview/")
        self.client.get("/api/security/overview/")
        results = self.client.get("/api/security/sessions/").json()["results"]
        target = next(r for r in results if not r["current"])
        key = UserSession.objects.get(pk=target["id"]).session_key
        resp = self.client.post(f"/api/security/sessions/{target['id']}/revoke/")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Session.objects.filter(session_key=key).exists())

    def test_cannot_revoke_another_users_session(self):
        stranger = make_user("stranger")
        c = Client()
        c.force_login(stranger)
        c.get("/api/security/overview/")
        row = UserSession.objects.get(user=stranger)
        resp = self.client.post(f"/api/security/sessions/{row.pk}/revoke/")
        self.assertEqual(resp.status_code, 404)


class SecurityApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user()
        self.client.force_login(self.user)

    def post(self, url, data=None):
        return self.client.post(url, data or {}, content_type=JSON)

    def test_overview_shape(self):
        data = self.client.get("/api/security/overview/").json()
        for key in ("two_factor", "sessions", "secrets", "checks", "idle_timeout_minutes"):
            self.assertIn(key, data)
        self.assertFalse(data["two_factor"]["enabled"])

    def test_setup_and_confirm_via_api(self):
        secret = self.post("/api/security/2fa/setup/").json()["secret"]
        resp = self.post("/api/security/2fa/confirm/", {"code": pyotp.TOTP(secret).now()})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.json()["recovery_codes"]), 10)
        self.assertTrue(two_factor.is_enabled(self.user))

    def test_confirm_wrong_code_returns_400(self):
        self.post("/api/security/2fa/setup/")
        self.assertEqual(self.post("/api/security/2fa/confirm/", {"code": "000000"}).status_code, 400)

    def test_disable_requires_password_and_code(self):
        secret = self.post("/api/security/2fa/setup/").json()["secret"]
        self.post("/api/security/2fa/confirm/", {"code": pyotp.TOTP(secret).now()})
        later = pyotp.TOTP(secret).at(int(time.time()) + 30)
        bad = self.post("/api/security/2fa/disable/", {"password": "nope", "code": later})
        self.assertEqual(bad.status_code, 400)
        ok = self.post("/api/security/2fa/disable/", {"password": PASSWORD, "code": later})
        self.assertEqual(ok.status_code, 200)
        self.assertFalse(two_factor.is_enabled(self.user))

    def test_password_change(self):
        self.assertEqual(self.post("/api/security/password/",
                                   {"current_password": "wrong", "new_password": "new-Strong-passphrase-92"}).status_code, 400)
        self.assertEqual(self.post("/api/security/password/",
                                   {"current_password": PASSWORD, "new_password": "short"}).status_code, 400)
        ok = self.post("/api/security/password/",
                       {"current_password": PASSWORD, "new_password": "new-Strong-passphrase-92"})
        self.assertEqual(ok.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("new-Strong-passphrase-92"))
        self.assertEqual(self.client.get("/api/security/overview/").status_code, 200)

    def test_secrets_are_write_only(self):
        value = "sk-live-0123456789abcdef"
        self.assertEqual(self.client.put("/api/security/secrets/", {"name": "Kraken-Demo", "value": value},
                                         content_type=JSON).status_code, 200)
        listing = self.client.get("/api/security/secrets/").json()["results"]
        self.assertEqual(listing[0]["name"], "kraken-demo")
        self.assertEqual(listing[0]["hint"], "cdef")
        self.assertNotIn(value, str(listing))
        self.assertNotIn(value, StoredSecret.objects.get().ciphertext)
        self.assertEqual(vault.get_secret(self.user, "kraken-demo"), value)
        self.assertEqual(self.client.delete("/api/security/secrets/kraken-demo/").status_code, 200)
        self.assertEqual(self.client.get("/api/security/secrets/").json()["results"], [])

    def test_invalid_secret_name_rejected(self):
        resp = self.client.put("/api/security/secrets/", {"name": "bad name!", "value": "x"}, content_type=JSON)
        self.assertEqual(resp.status_code, 400)

    def test_audit_shows_only_own_entries(self):
        other = make_user("someone")
        audit(self.user, "test_mine", "a")
        audit(other, "test_theirs", "b")
        actions = [r["action"] for r in self.client.get("/api/security/audit/?prefix=test_").json()["results"]]
        self.assertEqual(actions, ["test_mine"])


class ThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user()
        self.client.force_login(self.user)

    def test_sensitive_writes_are_limited(self):
        with mock.patch.object(SensitiveThrottle, "rate", "2/min"):
            codes = [self.client.put("/api/security/secrets/", {"name": f"key-{i}", "value": "v" * 12},
                                     content_type=JSON).status_code for i in range(3)]
        self.assertEqual(codes, [200, 200, 429])

    def test_reads_are_not_limited(self):
        with mock.patch.object(SensitiveThrottle, "rate", "1/min"):
            codes = [self.client.get("/api/security/secrets/").status_code for _ in range(4)]
        self.assertEqual(codes, [200, 200, 200, 200])


class HeaderTests(TestCase):
    def test_security_headers_present(self):
        resp = self.client.get(resolve_url(settings.LOGIN_URL))
        self.assertIn("frame-ancestors 'none'", resp["Content-Security-Policy"])
        self.assertEqual(resp["X-Content-Type-Options"], "nosniff")
        self.assertIn("camera=()", resp["Permissions-Policy"])


class CommandTests(TestCase):
    def test_reset_2fa_disables(self):
        user = make_user()
        enable_2fa(user)
        call_command("reset_2fa", user.username, stdout=StringIO())
        self.assertFalse(two_factor.is_enabled(user))

    def test_generate_key_is_valid_fernet_key(self):
        out = StringIO()
        call_command("generate_encryption_key", stdout=out, stderr=StringIO())
        Fernet(out.getvalue().strip().encode())