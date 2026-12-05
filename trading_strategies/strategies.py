from dataclasses import dataclass, field


@dataclass(frozen=True)
class StrategySpec:
    key: str
    variant: str
    name: str
    description: str
    regimes: tuple
    stop_mult: float
    target_rr: float
    horizon: int
    params: dict = field(default_factory=dict)


class Strategy:
    """masks(df, ctx) returns two boolean Series (long, short): True where the setup fires on a closed candle."""

    def __init__(self, spec):
        self.spec = spec

    def masks(self, df, ctx):
        raise NotImplementedError


class TrendPullback(Strategy):
    def masks(self, df, ctx):
        p = self.spec.params
        gap = ctx["plus_di"] - ctx["minus_di"]
        strong = ctx["adx"] >= p["adx_min"]
        up = (ctx["ema20"] > ctx["ema50"]) & (df["close"] > ctx["ema50"]) & strong & (gap >= p["di_gap"])
        down = (ctx["ema20"] < ctx["ema50"]) & (df["close"] < ctx["ema50"]) & strong & (-gap >= p["di_gap"])
        long = up & (df["low"] <= ctx["ema20"]) & (df["close"] > ctx["ema20"]) & (df["close"] > df["open"])
        short = down & (df["high"] >= ctx["ema20"]) & (df["close"] < ctx["ema20"]) & (df["close"] < df["open"])
        return long, short


class SqueezeBreakout(Strategy):
    def masks(self, df, ctx):
        squeezed_before = ctx["bw_pct"].shift(1) <= self.spec.params["squeeze_pct"]
        return ((df["close"] > ctx["don_high"]) & squeezed_before,
                (df["close"] < ctx["don_low"]) & squeezed_before)


class BollingerReversion(Strategy):
    def masks(self, df, ctx):
        p = self.spec.params
        ranging = ctx["adx"] < p["adx_max"]
        long = ranging & (df["close"] < ctx["bb_lower"]) & (ctx["rsi"] < p["rsi_low"])
        short = ranging & (df["close"] > ctx["bb_upper"]) & (ctx["rsi"] > 100 - p["rsi_low"])
        return long, short


CLASSES = {"trend_pullback": TrendPullback, "breakout": SqueezeBreakout, "mean_reversion": BollingerReversion}

SPECS = [
    StrategySpec("trend_pullback", "default", "Trend pullback",
                 "In a trend confirmed by ADX, buy a dip to the EMA20 that closes back with the trend.",
                 ("trending",), 1.5, 2.0, 24, {"adx_min": 20, "di_gap": 0}),
    StrategySpec("trend_pullback", "strict", "Trend pullback",
                 "As the default, but only in stronger, clearer trends.",
                 ("trending",), 1.5, 2.0, 24, {"adx_min": 25, "di_gap": 5}),
    StrategySpec("breakout", "default", "Squeeze breakout",
                 "After volatility compresses, enter a close beyond the prior 20-candle high or low.",
                 ("compression", "transition"), 1.5, 2.0, 24, {"squeeze_pct": 30}),
    StrategySpec("breakout", "strict", "Squeeze breakout",
                 "As the default, but only after very tight compression.",
                 ("compression", "transition"), 1.5, 2.0, 24, {"squeeze_pct": 15}),
    StrategySpec("mean_reversion", "default", "Mean reversion",
                 "In a ranging market, fade a close outside the Bollinger Bands with an extreme RSI.",
                 ("ranging",), 1.5, 1.0, 24, {"adx_max": 20, "rsi_low": 30}),
    StrategySpec("mean_reversion", "strict", "Mean reversion",
                 "As the default, but only in quieter ranges and at more extreme RSI.",
                 ("ranging",), 1.5, 1.0, 24, {"adx_max": 15, "rsi_low": 25}),
]


def all_strategies():
    return [CLASSES[spec.key](spec) for spec in SPECS]