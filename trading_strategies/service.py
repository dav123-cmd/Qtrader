import pandas as pd

from market_data.services import MarketDataService
from technical_analysis.frames import candles_to_frame

from .context import compute_context
from .evaluation import evaluate_strategy
from .models import StrategyVersion
from .strategies import all_strategies

MIN_CANDLES = 250


def latest_versions():
    """The newest evaluation of each strategy variant."""
    latest = {}
    for version in StrategyVersion.objects.all():  # newest first
        latest.setdefault((version.key, version.variant), version)
    return list(latest.values())


def validated_variants():
    return {(v.key, v.variant) for v in latest_versions() if v.status == StrategyVersion.Status.VALIDATED}


def evaluate_and_register(strategy, frames, markets=None, cost_r=0.05, holdout_fraction=0.2):
    result = evaluate_strategy(strategy, frames, markets, cost_r, holdout_fraction)
    spec = strategy.spec
    return StrategyVersion.objects.create(
        key=spec.key, variant=spec.variant, name=spec.name, status=result["status"], reason=result["reason"],
        params=spec.params, stop_mult=spec.stop_mult, target_rr=spec.target_rr, horizon=spec.horizon,
        cost_r=cost_r, instruments=sorted(frames),
        holdout_start=pd.Timestamp(result["holdout_start"]).to_pydatetime(),
        dev_trades=result["dev"]["trades"], holdout_trades=(result["holdout"] or {}).get("trades", 0),
        metrics={k: result[k] for k in ("dev", "stability", "by_market", "holdout")})


def _num(value):
    return None if pd.isna(value) else round(float(value), 2)


def current_setups(frame, strategies=None, validated=None):
    """The regime on the latest closed candle and which strategies fire on it."""
    strategies = strategies if strategies is not None else all_strategies()
    validated = validated_variants() if validated is None else validated
    ctx = compute_context(frame)
    last = ctx.iloc[-1]
    regime = str(last["regime"])

    setups = []
    for strategy in strategies:
        spec = strategy.spec
        long_mask, short_mask = strategy.masks(frame, ctx)
        for side, mask in (("long", long_mask), ("short", short_mask)):
            if bool(mask.iloc[-1]):
                setups.append({"key": spec.key, "variant": spec.variant, "name": spec.name, "side": side,
                               "fits_regime": regime in spec.regimes,
                               "validated": (spec.key, spec.variant) in validated,
                               "stop_mult": spec.stop_mult, "target_rr": spec.target_rr})
    return {
        "regime": regime,
        "metrics": {"adx": _num(last["adx"]), "atr_ratio": _num(last["atr_ratio"]), "bw_pct": _num(last["bw_pct"])},
        "suited": sorted({s.spec.name for s in strategies if regime in s.spec.regimes}),
        "setups": setups,
    }


def strategy_view(instrument, trade_timeframe):
    """Regime and active setups for the central AI. Strategies were evaluated on 1h only."""
    if trade_timeframe != "1h":
        return None
    result = MarketDataService().get_candles(instrument, "1h", limit=300)
    if result.data_type == "sample" or len(result.candles) < MIN_CANDLES:
        return None
    return current_setups(candles_to_frame(result.candles))