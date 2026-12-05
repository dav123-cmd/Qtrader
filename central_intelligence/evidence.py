from datetime import datetime, timezone
from trading_strategies.service import strategy_view
from market_data.constants import Timeframe
from market_data.providers.registry import get_provider
from technical_analysis.services import (analyze_instrument, multi_timeframe_for_instrument,
                                         structure_for_instrument)
import logging

from prediction_engine.inference import estimate_for_instrument

logger = logging.getLogger(__name__)
from .market_modules import get_module

# Which timeframes give context for each trading timeframe
TIMEFRAME_SETS = {
    "15m": ["4h", "1h", "15m", "5m"],
    "1h": ["1d", "4h", "1h", "15m"],
    "4h": ["1w", "1d", "4h", "1h"],
}


def gather_evidence(instrument, trade_timeframe="1h", limit=300, now=None):
    """Collect everything the decision step needs. Candles come from the shared cache."""
    if trade_timeframe not in TIMEFRAME_SETS:
        raise ValueError(f"trade_timeframe must be one of: {', '.join(TIMEFRAME_SETS)}")
    now = now or datetime.now(timezone.utc)

    trade_tf = Timeframe(trade_timeframe)
    analysis = analyze_instrument(instrument, trade_tf, limit=limit)
    structure = structure_for_instrument(instrument, trade_tf, limit=limit)
    mtf = multi_timeframe_for_instrument(
        instrument, [Timeframe(t) for t in TIMEFRAME_SETS[trade_timeframe]], limit=limit
    )
    module = get_module(instrument.market)
    try:
        model_estimate = estimate_for_instrument(instrument, trade_timeframe)
    except Exception:  # a model problem must never break an analysis
        logger.exception("Model estimate failed for %s", instrument.symbol)
        model_estimate = None
    try:
        strategies = strategy_view(instrument, trade_timeframe)
    except Exception:  # strategy context must never break an analysis
        logger.exception("Strategy view failed for %s", instrument.symbol)
        strategies = None   
    return {
        "instrument": instrument.symbol,
        "market": instrument.market,
        "trade_timeframe": trade_timeframe,
        "feed": get_provider(analysis["meta"]["source"]).data_type.value,
        "mtf": mtf,
        "analysis": analysis,
        "structure": structure,
        "model_estimate": model_estimate,
        "strategies": strategies,
        "market_view": module.assess(instrument, now) if module else None,
    }