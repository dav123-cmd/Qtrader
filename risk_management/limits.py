from dataclasses import dataclass

PROFILES = {
    "conservative": {"risk_per_trade_pct": 0.5, "max_daily_loss_pct": 2.0, "max_drawdown_pct": 10.0,
                     "max_open_positions": 3, "max_total_open_risk_pct": 2.0, "max_correlated": 1,
                     "max_consecutive_losses": 3, "max_leverage": 5.0},
    "moderate": {"risk_per_trade_pct": 1.0, "max_daily_loss_pct": 4.0, "max_drawdown_pct": 15.0,
                 "max_open_positions": 5, "max_total_open_risk_pct": 4.0, "max_correlated": 2,
                 "max_consecutive_losses": 4, "max_leverage": 10.0},
    "aggressive": {"risk_per_trade_pct": 2.0, "max_daily_loss_pct": 6.0, "max_drawdown_pct": 25.0,
                   "max_open_positions": 8, "max_total_open_risk_pct": 8.0, "max_correlated": 3,
                   "max_consecutive_losses": 5, "max_leverage": 20.0},
}

# No override can exceed these
HARD_CAPS = {"risk_per_trade_pct": 3.0, "max_daily_loss_pct": 10.0, "max_drawdown_pct": 30.0,
             "max_open_positions": 15, "max_total_open_risk_pct": 15.0, "max_correlated": 5,
             "max_consecutive_losses": 10, "max_leverage": 30.0}

INTEGER_LIMITS = ("max_open_positions", "max_correlated", "max_consecutive_losses")


@dataclass(frozen=True)
class Limits:
    risk_per_trade_pct: float
    max_daily_loss_pct: float
    max_drawdown_pct: float
    max_open_positions: int
    max_total_open_risk_pct: float
    max_correlated: int
    max_consecutive_losses: int
    max_leverage: float


def resolve_limits(profile, overrides=None):
    """Profile defaults, then the user's overrides, then the hard caps. Returns (Limits, clamped_names)."""
    values = dict(PROFILES.get(profile, PROFILES["conservative"]))
    for key, value in (overrides or {}).items():
        if key in values and value is not None:
            values[key] = value
    clamped = []
    for key, cap in HARD_CAPS.items():
        if values[key] > cap:
            values[key] = cap
            clamped.append(key)
    for key in INTEGER_LIMITS:
        values[key] = int(values[key])
    return Limits(**values), clamped