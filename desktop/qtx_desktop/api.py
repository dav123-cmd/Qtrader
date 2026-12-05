import threading

import requests

from .config import normalise_base_url

SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


class ApiError(Exception):
    def __init__(self, message, status=None, code=None, payload=None):
        super().__init__(message)
        self.status, self.code, self.payload = status, code, payload


class SessionExpired(ApiError):
    pass


class ApiClient:
    def __init__(self, base_url, session=None, timeout=15):
        self.base_url = normalise_base_url(base_url)
        self.session = session or requests.Session()
        self.timeout = timeout
        self._lock = threading.Lock()  # one request at a time keeps the cookie jar consistent
        self.session.headers.update({
            "User-Agent": "QuantumTraderX-Desktop/1.0",
            "Accept": "application/json",
            "X-QTX-Client": "desktop",
        })

    def _headers(self, method):
        if method in SAFE_METHODS:
            return {}
        return {"X-CSRFToken": self.session.cookies.get("csrftoken", ""),
                "Origin": self.base_url, "Referer": self.base_url + "/"}

    def _send(self, method, path, body=None):
        url = f"{self.base_url}/{path.lstrip('/')}"
        try:
            with self._lock:
                return self.session.request(method, url, json=body, headers=self._headers(method),
                                            timeout=self.timeout, allow_redirects=False)
        except requests.Timeout as exc:
            raise ApiError("The server took too long to answer.") from exc
        except requests.RequestException as exc:
            raise ApiError("Could not reach the server. Check the address and your connection.") from exc

    @staticmethod
    def _toggle_slash(path):
        base, sep, query = path.partition("?")
        base = base[:-1] if base.endswith("/") else base + "/"
        return base + sep + query

    @staticmethod
    def _json(resp):
        try:
            return resp.json()
        except ValueError:
            return None

    def request(self, method, path, body=None):
        method = method.upper()
        resp = self._send(method, path, body)
        if method == "GET" and (resp.status_code == 404 or 300 <= resp.status_code < 400):
            retry = self._send(method, self._toggle_slash(path), body)
            if retry.status_code < 300:
                resp = retry
        return self._handle(resp)

    def _handle(self, resp):
        data = self._json(resp)
        code = data.get("code") if isinstance(data, dict) else None
        detail = data.get("detail") if isinstance(data, dict) else None
        status = resp.status_code
        if 300 <= status < 400:
            raise ApiError(f"Unexpected redirect from the server (HTTP {status}).", status)
        if status in (401, 403) and (code == "session_expired" or
                                     (detail and "credentials were not provided" in str(detail).lower())):
            raise SessionExpired(str(detail or "Session expired."), status, code, data)
        if status >= 400:
            message = str(detail or f"Request failed (HTTP {status}).")
            if isinstance(data, dict) and data.get("reasons"):
                message += " " + " ".join(str(r) for r in data["reasons"])
            raise ApiError(message, status, code, data)
        if data is None:
            if not resp.content:
                return {}
            raise ApiError("The server did not return JSON. Is the address correct?", status)
        return data

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, body=None):
        return self.request("POST", path, body if body is not None else {})

    def login(self, username, password):
        return self.post("/api/auth/login/", {"username": username, "password": password})

    def verify(self, code):
        return self.post("/api/auth/verify/", {"code": code})

    def logout(self):
        try:
            self.post("/api/auth/logout/")
        except ApiError:
            pass

    def me(self):
        return self.get("/api/auth/me/")