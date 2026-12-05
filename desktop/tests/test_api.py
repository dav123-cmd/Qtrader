import unittest

import requests

from qtx_desktop.api import ApiClient, ApiError, SessionExpired


class FakeResponse:
    def __init__(self, status=200, data=None, text=""):
        self.status_code, self._data, self.text = status, data, text
        self.content = b"x" if (data is not None or text) else b""

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


class FakeSession:
    def __init__(self, *responses, exc=None):
        self.responses, self.exc = list(responses), exc
        self.calls, self.headers, self.cookies = [], {}, {}

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        if self.exc:
            raise self.exc
        return self.responses.pop(0) if self.responses else FakeResponse(200, {})


def client(*responses, exc=None, cookies=None):
    session = FakeSession(*responses, exc=exc)
    session.cookies.update(cookies or {})
    return ApiClient("http://localhost:8080", session=session), session


class ApiClientTests(unittest.TestCase):
    def test_login_sends_desktop_header_json_and_csrf(self):
        api, session = client(FakeResponse(200, {"status": "ok"}), cookies={"csrftoken": "tok"})
        api.login("trader", "pw")
        method, url, kw = session.calls[0]
        self.assertEqual((method, url), ("POST", "http://localhost:8080/api/auth/login/"))
        self.assertEqual(session.headers["X-QTX-Client"], "desktop")
        self.assertEqual(kw["json"], {"username": "trader", "password": "pw"})
        self.assertEqual(kw["headers"]["X-CSRFToken"], "tok")
        self.assertEqual(kw["headers"]["Origin"], "http://localhost:8080")
        self.assertEqual(kw["headers"]["Referer"], "http://localhost:8080/")

    def test_get_sends_no_csrf_or_origin(self):
        api, session = client(FakeResponse(200, {"a": 1}))
        api.get("/api/x/")
        self.assertEqual(session.calls[0][2]["headers"], {})

    def test_session_expired_code_raises_session_expired(self):
        api, _ = client(FakeResponse(401, {"detail": "Session expired.", "code": "session_expired"}))
        with self.assertRaises(SessionExpired):
            api.get("/api/x/")

    def test_missing_credentials_is_treated_as_expired_session(self):
        api, _ = client(FakeResponse(403, {"detail": "Authentication credentials were not provided."}))
        with self.assertRaises(SessionExpired):
            api.get("/api/x/")

    def test_two_factor_codes_are_plain_api_errors(self):
        api, _ = client(FakeResponse(403, {"detail": "Set up two-factor authentication first.", "code": "2fa_setup"}))
        with self.assertRaises(ApiError) as ctx:
            api.get("/api/x/")
        self.assertEqual(ctx.exception.code, "2fa_setup")
        self.assertNotIsInstance(ctx.exception, SessionExpired)

    def test_error_detail_and_gate_reasons_are_shown(self):
        api, _ = client(FakeResponse(400, {"detail": "Order blocked.", "reasons": ["One.", "Two."]}))
        with self.assertRaises(ApiError) as ctx:
            api.post("/api/x/")
        self.assertEqual(str(ctx.exception), "Order blocked. One. Two.")

    def test_html_answer_is_reported_clearly(self):
        api, _ = client(FakeResponse(200, None, text="<html>"))
        with self.assertRaises(ApiError) as ctx:
            api.get("/api/x/")
        self.assertIn("JSON", str(ctx.exception))

    def test_connection_failure_is_reported(self):
        api, _ = client(exc=requests.ConnectionError())
        with self.assertRaises(ApiError) as ctx:
            api.get("/api/x/")
        self.assertIn("Could not reach", str(ctx.exception))

    def test_timeout_is_reported(self):
        api, _ = client(exc=requests.Timeout())
        with self.assertRaises(ApiError) as ctx:
            api.get("/api/x/")
        self.assertIn("too long", str(ctx.exception))

    def test_get_retries_with_toggled_trailing_slash(self):
        api, session = client(FakeResponse(404, {"detail": "Not found."}), FakeResponse(200, {"ok": True}))
        self.assertEqual(api.get("/api/things"), {"ok": True})
        self.assertEqual(session.calls[1][1], "http://localhost:8080/api/things/")

    def test_post_redirect_is_an_error_not_followed(self):
        api, session = client(FakeResponse(302, None, text="moved"))
        with self.assertRaises(ApiError) as ctx:
            api.post("/api/x/")
        self.assertIn("redirect", str(ctx.exception))
        self.assertIs(session.calls[0][2]["allow_redirects"], False)

    def test_remote_plain_http_is_refused_at_construction(self):
        with self.assertRaises(ValueError):
            ApiClient("http://qtx.example.com")