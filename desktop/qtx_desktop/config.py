from urllib.parse import urlparse

LOCAL_HOSTS = {"localhost", "127.0.0.1"}
APP_ORG, APP_NAME = "QuantumTraderX", "Desktop"
DEFAULT_URL = "http://127.0.0.1:8080"
DEFAULT_IDLE_MINUTES = 30
REFRESH_SECONDS = 60


def normalise_base_url(raw):
    raw = (raw or "").strip().rstrip("/")
    if not raw:
        raise ValueError("Enter the server address.")
    if "://" not in raw:
        host = urlparse("//" + raw).hostname
        raw = ("http://" if host in LOCAL_HOSTS else "https://") + raw
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Enter a full address such as https://qtx.example.com")
    if parsed.scheme == "http" and parsed.hostname not in LOCAL_HOSTS:
        raise ValueError("Plain http is only allowed for localhost. Use https for remote servers.")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("Use the site address only, without a path.")
    return f"{parsed.scheme}://{parsed.netloc}"