import time

import pyotp
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase
from unittest import mock

from accounts import two_factor

User = get_user_model()
PASSWORD = "correct-horse-battery-1"
HDR = {"HTTP_X_QTX_CLIENT": "desktop"}
JSON = "application/json"


def make_user(name="trader"):
    return User.objects.create_user(username=name, email=f"{name}@example.com", password=PASSWORD)


def enable_2fa(user):
    t0 = time.time() - 120
    secret = two_factor.begin_setup(user)["secret"]
    two_factor.confirm_setup(user, pyotp.TOTP(secret).at(int(t0)), now=t0)
    return secret


class DesktopAuthTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user()

    def login(self, client=None, password=PASSWORD, username="trader", header=True):
        return (client or self.client).post(
            "/api/auth/login/", {"username": username, "password": password},
            content_type=JSON, **(HDR if header else {}))

    def test_login_requires_desktop_header(self):
        self.assertEqual(self.login(header=False).status_code, 400)

    def test_wrong_password_is_rejected(self):
        resp = self.login(password="nope")
        self.assertEqual(resp.status_code, 400)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_unknown_user_gets_the_same_message(self):
        wrong = self.login(password="nope").json()["detail"]
        unknown = self.login(username="ghost").json()["detail"]
        self.assertEqual(wrong, unknown)

    def test_login_without_2fa_signs_in(self):
        resp = self.login()
        self.assertEqual(resp.json()["status"], "ok")
        self.assertIn("_auth_user_id", self.client.session)

    def test_login_with_2fa_waits_for_code(self):
        enable_2fa(self.user)
        resp = self.login()
        self.assertEqual(resp.json()["status"], "2fa_required")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_verify_with_correct_code_signs_in(self):
        secret = enable_2fa(self.user)
        self.login()
        resp = self.client.post("/api/auth/verify/", {"code": pyotp.TOTP(secret).now()},
                                content_type=JSON, **HDR)
        self.assertEqual(resp.json()["status"], "ok")
        self.assertIn("_auth_user_id", self.client.session)
        self.assertTrue(self.client.session["2fa_ok"])

    def test_verify_with_wrong_code_fails(self):
        enable_2fa(self.user)
        self.login()
        resp = self.client.post("/api/auth/verify/", {"code": "000000"}, content_type=JSON, **HDR)
        self.assertEqual(resp.status_code, 400)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_verify_without_pending_login_fails(self):
        resp = self.client.post("/api/auth/verify/", {"code": "123456"}, content_type=JSON, **HDR)
        self.assertEqual(resp.status_code, 400)

    def test_pending_login_expires(self):
        secret = enable_2fa(self.user)
        self.login()
        session = self.client.session
        pending = session["pending_2fa"]
        pending["at"] -= 400
        session["pending_2fa"] = pending
        session.save()
        resp = self.client.post("/api/auth/verify/", {"code": pyotp.TOTP(secret).now()},
                                content_type=JSON, **HDR)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["code"], "pending_expired")

    def test_a_used_code_cannot_be_replayed(self):
        secret = enable_2fa(self.user)
        code = pyotp.TOTP(secret).now()
        self.login()
        self.client.post("/api/auth/verify/", {"code": code}, content_type=JSON, **HDR)
        other = Client()
        self.login(client=other)
        resp = other.post("/api/auth/verify/", {"code": code}, content_type=JSON, **HDR)
        self.assertEqual(resp.status_code, 400)

    def test_username_locks_after_repeated_failures(self):
        for _ in range(5):
            self.login(password="nope")
        resp = self.login()
        self.assertEqual(resp.status_code, 429)

    def test_ip_block_is_honoured(self):
        with mock.patch("desktop_app.api.auth_flow.ip_blocked", return_value=True):
            self.assertEqual(self.login().status_code, 429)

    def test_me_requires_sign_in(self):
        self.assertIn(Client().get("/api/auth/me/").status_code, (401, 403))

    def test_me_returns_username_after_login(self):
        self.login()
        self.assertEqual(self.client.get("/api/auth/me/").json()["username"], "trader")

    def test_logout_ends_the_session(self):
        self.login()
        self.assertEqual(self.client.post("/api/auth/logout/", {}, content_type=JSON).status_code, 200)
        self.assertIn(self.client.get("/api/auth/me/").status_code, (401, 403))

    def test_csrf_token_is_required_after_sign_in(self):
        strict = Client(enforce_csrf_checks=True)
        self.login(client=strict)
        self.assertIn("csrftoken", strict.cookies)
        self.assertEqual(strict.post("/api/auth/logout/", {}, content_type=JSON).status_code, 403)
        token = strict.cookies["csrftoken"].value
        ok = strict.post("/api/auth/logout/", {}, content_type=JSON, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(ok.status_code, 200)