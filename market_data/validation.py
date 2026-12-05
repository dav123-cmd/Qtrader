import math
from dataclasses import dataclass, field

from .constants import TIMEFRAME_SECONDS, Timeframe
from .types import CandleData


@dataclass
class ValidationReport:
    total: int = 0
    valid: int = 0
    issues: list = field(default_factory=list)
    gaps: list = field(default_factory=list)

    @property
    def ok(self):
        return not self.issues


def _problem(c: CandleData):
    if c.timestamp.tzinfo is None:
        return "naive timestamp"
    values = (c.open, c.high, c.low, c.close, c.volume)
    if any(not math.isfinite(v) for v in values):
        return "non-finite value"
    if min(c.open, c.high, c.low, c.close) <= 0:
        return "non-positive price"
    if c.volume < 0:
        return "negative volume"
    if c.high < max(c.open, c.close) or c.low > min(c.open, c.close) or c.high < c.low:
        return "inconsistent OHLC"
    return None


def detect_gaps(candles, timeframe):
    """Report missing candles. Weekend/holiday gaps in forex or stocks are expected;
    the caller decides which gaps matter for each market."""
    step = TIMEFRAME_SECONDS[Timeframe(timeframe)]
    gaps = []
    for prev, cur in zip(candles, candles[1:]):
        missing = round((cur.timestamp - prev.timestamp).total_seconds() / step) - 1
        if missing > 0:
            gaps.append({
                "after": prev.timestamp.isoformat(),
                "before": cur.timestamp.isoformat(),
                "missing": missing,
            })
    return gaps


def validate_candles(candles, timeframe):
    """Drop bad candles, remove duplicates, sort, and report. Never silently 'fixes' data."""
    report = ValidationReport(total=len(candles))
    good = []
    for c in candles:
        problem = _problem(c)
        if problem:
            report.issues.append(f"{c.timestamp.isoformat()}: {problem}")
        else:
            good.append(c)

    by_ts, duplicates = {}, 0
    for c in good:
        if c.timestamp in by_ts:
            duplicates += 1
        by_ts[c.timestamp] = c
    if duplicates:
        report.issues.append(f"{duplicates} duplicate timestamp(s) removed (last kept)")

    cleaned = sorted(by_ts.values(), key=lambda c: c.timestamp)
    report.valid = len(cleaned)
    report.gaps = detect_gaps(cleaned, timeframe)
    return cleaned, report