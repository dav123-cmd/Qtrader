from dataclasses import replace
from itertools import product

from trading_strategies.strategies import CLASSES, SPECS

# Small, fixed grids. Keeping them small limits how much a walk-forward search can overfit.
GRIDS = {
    "trend_pullback": {"adx_min": [18, 20, 25], "di_gap": [0, 5]},
    "breakout": {"squeeze_pct": [10, 15, 20, 30, 40]},
    "mean_reversion": {"adx_max": [15, 20, 25], "rsi_low": [25, 30, 35]},
}


def grid_combos(grid):
    keys = sorted(grid)
    return [dict(zip(keys, values)) for values in product(*(grid[k] for k in keys))]


def base_spec(key, variant="default"):
    for spec in SPECS:
        if spec.key == key and spec.variant == variant:
            return spec
    raise KeyError(f"Unknown strategy {key}/{variant}")


def make_strategy(key, variant="default"):
    """Returns build(params=None): a strategy with the base parameters, optionally overridden."""
    spec = base_spec(key, variant)

    def build(params=None):
        merged = {**spec.params, **(params or {})}
        return CLASSES[key](replace(spec, variant="custom" if params else variant, params=merged))

    return build