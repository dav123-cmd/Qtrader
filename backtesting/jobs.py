import logging

import pandas as pd
from django.conf import settings
from django.utils import timezone

from market_data.models import Instrument
from notifications.service import notify
from prediction_engine.history import load_stored_candles

from .engine import DEFAULT_SPREAD_PCT, BacktestConfig, BacktestError, run_backtest
from .grids import GRIDS, make_strategy
from .models import BacktestRun
from .walkforward import walk_forward

logger = logging.getLogger(__name__)


def load_frames(timeframe="1h", min_candles=600, symbols=None):
    frames, markets = {}, {}
    for instrument in Instrument.objects.filter(is_active=True):
        if symbols and instrument.symbol not in symbols:
            continue
        provider = settings.MARKET_DATA["PROVIDERS"].get(instrument.market)
        if provider in (None, "mock"):
            continue
        candles = load_stored_candles(instrument, timeframe, provider)
        if len(candles) >= min_candles:
            frames[instrument.symbol], markets[instrument.symbol] = candles, instrument.market
    return frames, markets


def _timestamp(value):
    return pd.to_datetime(value, utc=True) if value else None


def run_backtest_job(run):
    """Runs one BacktestRun to completion and stores the outcome on it. Never raises."""
    run.status, run.started_at = BacktestRun.Status.RUNNING, timezone.now()
    run.save(update_fields=["status", "started_at"])
    config = run.config
    try:
        frames, markets = load_frames(min_candles=config.get("min_candles", 600), symbols=config.get("instruments"))
        if not frames:
            raise BacktestError("No instrument has enough stored real candles. Run collect_history first.")
        build = make_strategy(config["strategy"], config.get("variant", "default"))
        if run.kind == "replay":
            spreads = {**DEFAULT_SPREAD_PCT, **getattr(settings, "PAPER", {}).get("SPREAD_PCT", {})}
            run.results = run_backtest(frames, markets, build(None), BacktestConfig(
                start_equity=float(config.get("start_equity", 10000)), profile=config.get("profile", "moderate"),
                overrides=config.get("overrides", {}), spread_pct=spreads,
                start=_timestamp(config.get("start")), end=_timestamp(config.get("end"))))
        else:
            run.results = walk_forward(frames, build, GRIDS[config["strategy"]],
                                       config.get("train_candles", 2000), config.get("test_candles", 500),
                                       config.get("cost_r", 0.05))
        run.status = BacktestRun.Status.COMPLETED
    except BacktestError as exc:
        run.status, run.error = BacktestRun.Status.FAILED, str(exc)[:300]
    except Exception:
        logger.exception("Backtest %s failed", run.id)
        run.status, run.error = BacktestRun.Status.FAILED, "Unexpected error. See the worker log for details."
    run.finished_at = timezone.now()
    run.save()

    if run.user:
        notify(run.user, "system", f"Backtest {run.status}: {run.kind.replace('_', ' ')} {run.strategy}",
               run.error or "Open the Backtesting page to see the results.", {"link": "/backtesting/"},
               dedupe_key=f"backtest:{run.id}")
    return run