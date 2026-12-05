from datetime import datetime, timezone

import requests

from ..constants import DataType, Market, Timeframe
from ..timeutils import to_utc
from ..types import CandleData, Quote
from .base import BaseProvider, ProviderError, SymbolNotSupported


class KrakenProvider(BaseProvider):
    """Kraken public spot API. No key needed. Crypto only."""

    name = "kraken"
    supported_markets = (Market.CRYPTO,)
    data_type = DataType.LIVE
    base_url = "https://api.kraken.com/0/public"

    interval_minutes = {
        Timeframe.M1: 1, Timeframe.M5: 5, Timeframe.M15: 15, Timeframe.M30: 30,
        Timeframe.H1: 60, Timeframe.H4: 240, Timeframe.D1: 1440, Timeframe.W1: 10080,
    }

    def _get(self, path, params):
        try:
            resp = requests.get(f"{self.base_url}/{path}", params=params, timeout=10)
            resp.raise_for_status()
            payload = resp.json()
        except (requests.RequestException, ValueError) as exc:
            raise ProviderError(f"Kraken request failed: {exc}") from exc

        errors = payload.get("error") or []
        if errors:
            message = "; ".join(errors)
            if "Unknown asset pair" in message:
                raise SymbolNotSupported(f"Kraken does not list {params.get('pair')}")
            raise ProviderError(f"Kraken error: {message}")
        return payload["result"]

    def get_candles(self, symbol, timeframe, limit=500, end=None):
        """Most recent closed candles (at most 719). `end` is not supported by this endpoint."""
        interval = self.interval_minutes[Timeframe(timeframe)]
        result = self._get("OHLC", {"pair": symbol, "interval": interval})

        # The result key can differ from the pair we asked for (e.g. XXBTZUSD).
        rows = next((v for k, v in result.items() if k != "last"), [])
        rows = rows[:-1]  # the final row is the candle still forming

        candles = [
            CandleData(
                timestamp=to_utc(int(r[0])),
                open=float(r[1]), high=float(r[2]), low=float(r[3]), close=float(r[4]),
                volume=float(r[6]),
            )
            for r in rows
        ]
        return candles[-limit:]

    def get_quote(self, symbol):
        result = self._get("Ticker", {"pair": symbol})
        data = next(iter(result.values()))
        return Quote(
            symbol=symbol,
            price=float(data["c"][0]),
            timestamp=datetime.now(timezone.utc),
            data_type=self.data_type,
            bid=float(data["b"][0]),
            ask=float(data["a"][0]),
        )