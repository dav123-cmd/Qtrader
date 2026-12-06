import getpass

from qtx_desktop.api import ApiClient, ApiError
from qtx_desktop.registry import EXPLORER_PAGES


def main():
    url = input("Server [http://127.0.0.1:8000]: ").strip() or "http://127.0.0.1:8000"
    client = ApiClient(url)
    result = client.login(input("Username: ").strip(), getpass.getpass("Password: "))
    print("login ->", result)
    if result.get("status") == "2fa_required":
        print("verify ->", client.verify(input("Authenticator code: ").strip()))
    paths = ["/api/auth/me/", "/api/system/status/", "/api/security/overview/",
             "/api/execution/connections/", "/api/execution/orders/"] + [p for _, _, p in EXPLORER_PAGES]
    for path in paths:
        try:
            data = client.get(path)
            print("OK  ", path, "->", type(data).__name__, repr(data)[:100])
        except ApiError as exc:
            print("FAIL", path, "->", exc.status, exc.code, exc)


main()