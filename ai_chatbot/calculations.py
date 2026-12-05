import math
from risk_management.sizing import LOT_SIZE, CalculationError, position_size  # noqa: F401
LOT_SIZE = 100_000


class CalculationError(ValueError):
    pass


def position_size(symbol, market, balance, risk_pct, entry, stop):
    """Units to trade so that hitting the stop loses about risk_pct of the balance."""
    if min(balance, risk_pct, entry, stop) <= 0:
        raise CalculationError("All inputs must be positive numbers.")
    if entry == stop:
        raise CalculationError("Entry and stop-loss must be different prices.")

    risk_amount = balance * risk_pct / 100
    distance = abs(entry - stop)
    assumptions = [
        "The account currency is USD.",
        "Spread, commission, swaps, margin and leverage are not included.",
    ]

    lots = None
    if market == "forex" and len(symbol) == 6:
        base, quote = symbol[:3], symbol[3:]
        if quote == "USD":
            risk_per_unit = distance
        elif base == "USD":
            risk_per_unit = distance / entry  # the loss is in the quote currency; convert to USD
        else:
            raise CalculationError(
                f"{symbol} is a cross pair. It needs a conversion rate that is not available here.")
        units = risk_amount / risk_per_unit
        lots = units / LOT_SIZE
        notional = units if base == "USD" else units * entry
    else:
        risk_per_unit = distance
        units = risk_amount / risk_per_unit
        if market == "stocks":
            units = math.floor(units)  # whole shares only
            assumptions.append("Shares are rounded down to a whole number.")
        if market == "commodities":
            assumptions.append("Futures contract sizes are not modelled; units are the underlying (for example ounces).")
        notional = units * entry

    return {
        "risk_amount": round(risk_amount, 2),
        "units": round(units, 4),
        "lots": None if lots is None else round(lots, 4),
        "notional": round(notional, 2),
        "stop_distance": round(distance, 8),
        "stop_distance_pct": round(distance / entry * 100, 4),
        "actual_risk": round(units * risk_per_unit, 2),
        "assumptions": assumptions,
    }