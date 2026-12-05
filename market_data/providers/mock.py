import hashlib
import random
from datetime import datetime, timezone

from ..constants import DataType, Market, TIMEFRAME_SECONDS, Timeframe
from ..timeutils import to_utc
from ..types import CandleData, Quote
from .base import BaseProvider


class MockProvider(BaseProvider):
    """Deterministic synthetic data for offline development. NOT real prices."""

    name = "mock"
    supported_markets = tuple(Market)
    data_type = DataType.SAMPLE

    def get_candles(self, symbol, timeframe, limit=500, end=None):
        tf = Timeframe(timeframe)
        step = TIMEFRAME_SECONDS[tf]
        end_dt = to_utc(end) if end else datetime.now(timezone.utc)
        end_epoch = int(end_dt.timestamp()) // step * step
        start_epoch = end_epoch - (limit - 1) * step

        seed = int(hashlib.sha256(f"{symbol}:{tf.value}".encode()).hexdigest()[:12], 16)
        rng = random.Random(seed)

        price, candles = 100.0, []
        for i in range(limit):
            ts = datetime.fromtimestamp(start_epoch + i * step, tz=timezone.utc)
            o = price
            c = max(0.01, o * (1 + rng.uniform(-0.004, 0.004)))
            h = max(o, c) * (1 + rng.uniform(0, 0.002))
            l = min(o, c) * (1 - rng.uniform(0, 0.002))
            candles.append(CandleData(
                ts, round(o, 5), round(h, 5), round(l, 5), round(c, 5),
                round(rng.uniform(100, 1000), 2),
            ))
            price = c
        return candles

    def get_quote(self, symbol):
        last = self.get_candles(symbol, Timeframe.M1, limit=60)[-1]
        return Quote(symbol=symbol, price=last.close,
                     timestamp=datetime.now(timezone.utc), data_type=self.data_type)