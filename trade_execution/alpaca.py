"""Minimal Alpaca PAPER trading client. Live trading is deliberately not supported."""
import requests
from django.conf import settings

PAPER_BASE = "https://paper-api.alpaca.markets"


class BrokerError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class BrokerTimeout(BrokerError):
    pass


class AlpacaPaperClient:
    def __init__(self, key_id, secret_key, base_url=PAPER_BASE, session=None):
        if base_url.rstrip("/") != PAPER_BASE:
            raise BrokerError("Only the Alpaca paper endpoint is supported.")
        self._headers = {
            "APCA-API-KEY-ID": key_id,
            "APCA-API-SECRET-KEY": secret_key,
            "Accept": "application/json",
        }
        self.session = session or requests.Session()

    def _request(self, method, path, params=None, payload=None):
        try:
            resp = self.session.request(
                method, PAPER_BASE + path, headers=self._headers, params=params, json=payload,
                timeout=settings.BROKERS["TIMEOUT_SECONDS"],
            )
        except requests.Timeout as exc:  # never retried: an order may or may not have been placed
            raise BrokerTimeout("The broker did not answer in time.") from exc
        except requests.RequestException as exc:
            raise BrokerError("Could not reach the broker.") from exc
        if resp.status_code >= 400:
            try:
                message = resp.json().get("message") or resp.text
            except (ValueError, AttributeError):
                message = resp.text
            raise BrokerError(str(message)[:300], resp.status_code)
        if not resp.content:
            return {}
        try:
            return resp.json()
        except ValueError as exc:
            raise BrokerError("Unreadable broker response.") from exc

    def account(self):
        return self._request("GET", "/v2/account")

    def positions(self):
        data = self._request("GET", "/v2/positions")
        return data if isinstance(data, list) else []

    def orders(self, status="all", limit=100):
        data = self._request("GET", "/v2/orders",
                             params={"status": status, "limit": limit, "direction": "desc", "nested": "true"})
        return data if isinstance(data, list) else []

    def submit_bracket(self, intent, client_order_id):
        payload = {
            "symbol": intent.symbol,
            "qty": str(intent.qty),
            "side": "buy",
            "type": "market",
            "time_in_force": settings.BROKERS.get("TIME_IN_FORCE", "gtc"),
            "order_class": "bracket",
            "take_profit": {"limit_price": f"{intent.target:.2f}"},
            "stop_loss": {"stop_price": f"{intent.stop:.2f}"},
            "client_order_id": client_order_id,
        }
        return self._request("POST", "/v2/orders", payload=payload)

    def cancel_all(self):
        data = self._request("DELETE", "/v2/orders")
        return data if isinstance(data, list) else []