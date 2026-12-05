from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from .constants import DataType


@dataclass(frozen=True)
class CandleData:
    timestamp: datetime  # candle open time, timezone-aware UTC
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class Quote:
    symbol: str
    price: float
    timestamp: datetime
    data_type: DataType
    bid: Optional[float] = None
    ask: Optional[float] = None