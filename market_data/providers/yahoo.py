from datetime import datetime, timedelta, timezone

import pandas as pd
import yfinance as yf

from ..constants import DataType, Market, TIMEFRAME_SECONDS, Timeframe
from ..timeutils import to_utc
from ..types import CandleData, Quote
from .base import BaseProvider, ProviderError


class YahooProvider(BaseProvider):
    """Yahoo Finance via yfinance. Unofficial, personal use only, labelled DELAYED."""

    name = "yahoo"
    supported_markets = (Market.FOREX, Market.STOCKS, Market.COMMODITIES, Market.INDICES)
    data_type = DataType.DELAYED

    # timeframe -> (yahoo interval, history period, resample rule or None)
    FETCH = {
        Timeframe.M1: ("1m", "7d", None),
        Timeframe.M5: ("5m", "60d", None),
        Timeframe.M15: ("15m", "60d", None),
        Timeframe.M30: ("30m", "60d", None),
        Timeframe.H1: ("1h", "1y", None),
        Timeframe.H4: ("1h", "1y", "4h"),   # Yahoo has no 4h, so build it from 1h
        Timeframe.D1: ("1d", "5y", None),
        Timeframe.W1: ("1wk", "10y", None),
    }

    def _history(self, symbol, interval, period):
        try:
            df = yf.Ticker(symbol).history(
                period=period, interval=interval, auto_adjust=False, actions=False
            )
        except Exception as exc:
            raise ProviderError(f"Yahoo request failed: {exc}") from exc
        if df is None or df.empty:
            raise ProviderError(
                f"Yahoo returned no data for {symbol} ({interval}). "
                "The symbol may be wrong, or Yahoo may be limiting requests."
            )
        return df

    @staticmethod
    def _resample(df, rule):
        df = df.tz_convert("UTC")
        out = df.resample(rule).agg(
            {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
        )
        return out.dropna(subset=["Open", "High", "Low", "Close"])

    @staticmethod
    def _to_candles(df, tf):
        candles = []
        for ts, row in df.iterrows():
            if tf in (Timeframe.D1, Timeframe.W1):
                # Daily/weekly bars: keep the exchange's calendar date, stamped at 00:00 UTC
                stamp = datetime(ts.year, ts.month, ts.day, tzinfo=timezone.utc)
            else:
                stamp = to_utc(ts.to_pydatetime())
            prices = [row["Open"], row["High"], row["Low"], row["Close"]]
            if any(pd.isna(p) for p in prices):
                continue
            volume = 0.0 if pd.isna(row["Volume"]) else float(row["Volume"])
            candles.append(CandleData(
                stamp, float(row["Open"]), float(row["High"]),
                float(row["Low"]), float(row["Close"]), volume,
            ))
        return candles

    def get_candles(self, symbol, timeframe, limit=500, end=None):
        """Most recent closed candles. `end` is not supported."""
        tf = Timeframe(timeframe)
        interval, period, rule = self.FETCH[tf]
        df = self._history(symbol, interval, period)
        if rule:
            df = self._resample(df, rule)

        candles = self._to_candles(df, tf)

        # Drop the candle that is still forming (conservative: its close time is in the future)
        step = timedelta(seconds=TIMEFRAME_SECONDS[tf])
        now = datetime.now(timezone.utc)
        candles = [c for c in candles if c.timestamp + step <= now]
        return candles[-limit:]

    def get_quote(self, symbol):
        df = self._history(symbol, "1m", "5d").dropna(subset=["Close"])
        if df.empty:
            raise ProviderError(f"Yahoo returned no price for {symbol}")
        return Quote(
            symbol=symbol,
            price=float(df.iloc[-1]["Close"]),
            timestamp=to_utc(df.index[-1].to_pydatetime()),  # when the price was observed
            data_type=self.data_type,
        )