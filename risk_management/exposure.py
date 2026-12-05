from dataclasses import dataclass

US_EQUITY_INDICES = {"NAS100", "SPX500", "US30"}
COMMODITY_CLUSTERS = {"XAUUSD": "metals", "XAGUSD": "metals", "WTIUSD": "energy", "NATGAS": "energy"}


@dataclass(frozen=True)
class PositionExposure:
    symbol: str
    market: str
    side: str            # "long" or "short"
    risk_amount: float   # what the position stands to lose at its stop, in account currency


def exposures(symbol, market, side):
    """The (cluster, sign) pairs a position is exposed to. Direction matters: long EURUSD is long EUR and short USD."""
    sign = 1 if side == "long" else -1
    if market == "forex" and len(symbol) == 6:
        return [(symbol[:3], sign), (symbol[3:], -sign)]
    if market == "crypto":
        return [("crypto", sign)]
    if market == "stocks":
        return [("us_equities", sign)]
    if market == "indices":
        return [("us_equities" if symbol in US_EQUITY_INDICES else "europe_equities", sign)]
    if market == "commodities":
        return [(COMMODITY_CLUSTERS.get(symbol, symbol), sign)]
    return [(symbol, sign)]


# Paper trading (Phase 12) registers a function here that returns the user's open positions.
_providers = []


def register_position_provider(provider):
    if provider not in _providers:
     _providers.append(provider)


def unregister_position_provider(provider):
    if provider in _providers:
        _providers.remove(provider)


def open_positions(user):
    positions = []
    for provider in _providers:
        positions.extend(provider(user))
    return positions