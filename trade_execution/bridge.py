from .gates import OrderIntent
from .service import ExecutionError

# ASSUMPTION: edit the right-hand names to match paper_trading.models.PaperPosition (see Step 4).
FIELD_MAP = {
    "instrument": "instrument",
    "direction": "side",
    "size": "units",
    "entry": "planned_entry",
    "stop": "stop_loss",
    "target": "take_profit",
    "created": "created_at",
    "owner": "user",
}




LONG_WORDS = ("long", "buy", "bull", "bullish")


def load_paper_position(user, pk):
    from paper_trading.models import PaperPosition
    try:
        return PaperPosition.objects.filter(pk=int(pk), **{FIELD_MAP["owner"]: user}).first()
    except (TypeError, ValueError):
        return None


def intent_from_paper_position(position, qty=None):
    def get(key):
        return getattr(position, FIELD_MAP[key])

    instrument = get("instrument")
    market = getattr(instrument, "market", "stocks")
    market = str(getattr(market, "value", market)).lower()
    if market not in ("stocks", "stock"):
        raise ExecutionError("Only stock positions can be sent to Alpaca.")
    entry = get("entry")
    if entry is None:
        raise ExecutionError("This paper position has no entry price yet.")
    side = "buy" if str(get("direction")).lower() in LONG_WORDS else "sell"
    return OrderIntent(
        symbol=str(getattr(instrument, "symbol", instrument)).upper(),
        side=side,
        qty=int(qty) if qty else int(float(get("size"))),
        entry_hint=float(entry), stop=float(get("stop")), target=float(get("target")),
        source="paper_position", paper_position_id=position.pk, created_at=get("created"),
    )