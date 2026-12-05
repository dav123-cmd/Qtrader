import pandas as pd

from market_data.models import Candle

COLUMNS = ["open", "high", "low", "close", "volume"]


def load_stored_candles(instrument, timeframe, source):
    """Stored real candles for one instrument and provider, oldest first. Sample data is never loaded."""
    rows = (Candle.objects
            .filter(instrument=instrument, timeframe=timeframe, source=source)
            .exclude(data_type="sample")
            .order_by("timestamp")
            .values_list("timestamp", *COLUMNS))
    frame = pd.DataFrame(list(rows), columns=["timestamp"] + COLUMNS)
    if frame.empty:
        return pd.DataFrame(columns=COLUMNS, index=pd.DatetimeIndex([], tz="UTC", name="timestamp"))
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True)
    return frame.set_index("timestamp")[COLUMNS].astype(float)