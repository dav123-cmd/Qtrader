
import getpass

from qtx_desktop.api import ApiClient, ApiError
from qtx_desktop.registry import EXPLORER_PAGES


def main():
    url = (
        input("Server [http://127.0.0.1:8000]: ").strip()
        or "http://127.0.0.1:8000"
    )

    client = ApiClient(url)

    try:
        username = input("Username: ").strip()
        password = getpass.getpass("Password: ")

        result = client.login(username, password)

        print("Login status:", result.get("status"))

        if result.get("status") == "2fa_required":
            code = input("Authenticator code: ").strip()
            result = client.verify(code)

            print("Verification status:", result.get("status"))

        # Stop if authentication was unsuccessful.
        if result.get("status") not in ("ok", "success", "authenticated"):
            print("Authentication unsuccessful. Stopping.")
            return

        paths = [
            "/api/auth/me/",
            "/api/system/status/",
            "/api/security/overview/",
            "/api/execution/connections/",
            "/api/execution/orders/",
        ]

        paths.extend(
            path for _, _, path in EXPLORER_PAGES
        )

        print("\nTesting API endpoints...\n")

        for path in paths:
            try:
                data = client.get(path)

                print(
                    "OK  ",
                    path,
                    "->",
                    type(data).__name__,
                    repr(data)[:100]
                )

            except ApiError as exc:
                print(
                    "FAIL",
                    path,
                    "->",
                    exc.status,
                    exc.code,
                    str(exc)
                )

    except ApiError as exc:
        print("API ERROR:", exc)

    except KeyboardInterrupt:
        print("\nOperation cancelled.")

    except Exception as exc:
        print("UNEXPECTED ERROR:", type(exc).__name__, str(exc))


if __name__ == "__main__":
    main()
