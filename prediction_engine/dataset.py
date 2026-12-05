from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from django.conf import settings

from market_data.models import Instrument
from technical_analysis import indicators as ind

from .features import FEATURE_COLUMNS, build_features
from .history import load_stored_candles
from .labels import label_frame

LABEL_COLUMNS = ["y_long", "y_short", "r_long", "r_short", "outcome_long", "outcome_short", "label_end"]


@dataclass(frozen=True)
class DatasetConfig:
    timeframe: str = "1h"
    horizon: int = 24
    stop_mult: float = 1.5
    target_rr: float = 2.0
    min_candles: int = 400


def build_instrument_frame(candles, symbol, market, config):
    features = build_features(candles)
    atr = ind.atr(candles["high"], candles["low"], candles["close"], 14)
    labels = label_frame(candles, atr, config.stop_mult, config.target_rr, config.horizon)
    frame = pd.concat([features, labels], axis=1)
    frame.insert(0, "market", market)
    frame.insert(0, "instrument", symbol)
    return frame.dropna(subset=FEATURE_COLUMNS + ["y_long", "y_short", "label_end"])


def build_dataset(config=None):
    """Pool every instrument that has enough stored real candles. Returns (dataset, skipped)."""
    config = config or DatasetConfig()
    frames, skipped = [], []
    for instrument in Instrument.objects.filter(is_active=True):
        provider = settings.MARKET_DATA["PROVIDERS"].get(instrument.market)
        if provider in (None, "mock"):
            skipped.append((instrument.symbol, f"provider is {provider}"))
            continue
        candles = load_stored_candles(instrument, config.timeframe, provider)
        if len(candles) < config.min_candles:
            skipped.append((instrument.symbol, f"only {len(candles)} stored candles"))
            continue
        frames.append(build_instrument_frame(candles, instrument.symbol, instrument.market, config))

    if not frames:
        return pd.DataFrame(), skipped
    return pd.concat(frames).sort_index(kind="stable"), skipped


def describe_dataset(df, config):
    if df.empty:
        return {"rows": 0}
    stats = {
        "rows": len(df),
        "start": df.index.min().isoformat(),
        "end": df.index.max().isoformat(),
        "instruments": df["instrument"].value_counts().to_dict(),
        "horizon_candles": config.horizon,
        "break_even_hit_rate": round(1 / (1 + config.target_rr), 4),
        "sides": {},
        "note": ("Neighbouring rows share most of their future candles, so the effective number of "
                 f"independent samples is roughly rows / {config.horizon}."),
    }
    for side in ("long", "short"):
        outcome = df[f"outcome_{side}"]
        stats["sides"][side] = {
            "target_rate": round(float((outcome == 1).mean()), 4),
            "stop_rate": round(float((outcome == -1).mean()), 4),
            "timeout_rate": round(float((outcome == 0).mean()), 4),
            "mean_r": round(float(df[f"r_{side}"].mean()), 4),
        }
    return stats


def default_path(config):
    return Path(settings.DATASET_DIR) / f"trade_outcome_{config.timeframe}_h{config.horizon}.csv.gz"


def save_dataset(df, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    out = df.copy()
    out.index.name = "timestamp"
    out.to_csv(path, compression="gzip")


def load_dataset(path):
    df = pd.read_csv(path, index_col="timestamp")
    df.index = pd.to_datetime(df.index, utc=True)
    df["label_end"] = pd.to_datetime(df["label_end"], utc=True)
    return df