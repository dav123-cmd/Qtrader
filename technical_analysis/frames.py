import pandas as pd


def candles_to_frame(candles):
    """List of CandleData -> DataFrame indexed by UTC timestamp."""
    index = pd.DatetimeIndex([c.timestamp for c in candles], name="timestamp")
    return pd.DataFrame({
        "open": [c.open for c in candles],
        "high": [c.high for c in candles],
        "low": [c.low for c in candles],
        "close": [c.close for c in candles],
        "volume": [c.volume for c in candles],
    }, index=index)