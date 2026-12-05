from market_data.providers.base import ProviderError
from market_data.services import MarketDataService
from market_data.providers.base import SymbolNotSupported
from .multi_timeframe import combine_timeframes, summarize_timeframe
from .engine import analyze_frame
from .frames import candles_to_frame
from .structure import analyze_structure


def _load(instrument, timeframe, limit):
    result = MarketDataService().get_candles(instrument, timeframe, limit=limit)
    if not result.candles:
        raise ProviderError(f"No candles available for {instrument.symbol}")
    return result, candles_to_frame(result.candles)


def _meta(instrument, result):
    return {
        "symbol": instrument.symbol,
        "timeframe": result.timeframe,
        "source": result.source,
        "data_type": result.data_type,
        "from_cache": result.from_cache,
        "data_quality": {"issues": len(result.report.issues), "gaps": len(result.report.gaps)},
    }


def analyze_instrument(instrument, timeframe, limit=300):
    result, frame = _load(instrument, timeframe, limit)
    analysis = analyze_frame(frame, timeframe=result.timeframe)
    analysis["meta"].update(_meta(instrument, result))
    return analysis


def structure_for_instrument(instrument, timeframe, limit=300, strength=3):
    result, frame = _load(instrument, timeframe, limit)
    analysis = analyze_structure(frame, strength=strength)
    analysis["meta"].update(_meta(instrument, result))
    return analysis

def multi_timeframe_for_instrument(instrument, timeframes, limit=300):
    summaries, errors = [], {}
    for timeframe in timeframes:
        try:
            result, frame = _load(instrument, timeframe, limit)
        except SymbolNotSupported:
            raise  # the symbol is unavailable at every timeframe
        except ProviderError as exc:
            errors[timeframe.value] = str(exc)
            continue
        analysis = analyze_frame(frame, timeframe=result.timeframe)
        structure = analyze_structure(frame)
        summary = summarize_timeframe(result.timeframe, analysis, structure)
        summary["source"] = result.source
        summary["data_type"] = result.data_type
        summaries.append(summary)

    if len(summaries) < 2:
        detail = "; ".join(f"{k}: {v}" for k, v in errors.items()) or "no data"
        raise ProviderError(f"Not enough timeframes returned data ({detail})")

    combined = combine_timeframes(summaries)
    combined["meta"] = {
        "symbol": instrument.symbol,
        "requested": [t.value for t in timeframes],
        "used": [s["timeframe"] for s in combined["timeframes"]],
        "errors": errors,
    }
    return combined