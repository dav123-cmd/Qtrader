from market_data.services import MarketDataService
from technical_analysis.frames import candles_to_frame

from .features import build_features
from .models import ModelVersion
from .registry import load_model

MIN_CANDLES = 250


def _newest_validated_per_side(symbol, timeframe):
    chosen = {}
    for version in ModelVersion.objects.filter(status=ModelVersion.Status.VALIDATED, timeframe=timeframe):
        if symbol in version.instruments and version.side not in chosen:  # ordered newest first
            chosen[version.side] = version
    return chosen


def estimate_for_instrument(instrument, trade_timeframe):
    """P(target before stop) for long and short setups, from validated models only. None if not applicable."""
    if trade_timeframe != "1h":
        return None  # the models were trained on 1h candles
    versions = _newest_validated_per_side(instrument.symbol, "1h")
    if not versions:
        return None

    result = MarketDataService().get_candles(instrument, "1h", limit=300)
    if result.data_type == "sample" or len(result.candles) < MIN_CANDLES:
        return None
    features = build_features(candles_to_frame(result.candles)).iloc[[-1]]  # the last closed candle

    estimates = {}
    for side, version in versions.items():
        row = features[version.feature_columns]
        if row.isna().any(axis=None):
            continue
        probability = float(load_model(version).predict_proba(row.to_numpy(dtype=float))[0, 1])
        estimates[side] = {
            "probability": probability, "threshold": version.threshold, "base_rate": version.base_rate,
            "model_id": version.id, "algorithm": version.algorithm,
            "trained_through": version.trained_through.isoformat(),
        }
    return estimates or None