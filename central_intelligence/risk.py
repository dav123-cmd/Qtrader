from risk_management.limits import PROFILES
from risk_management.service import assess_decision

# Kept for the chatbot, which imports it
RISK_PER_TRADE_PCT = {name: p["risk_per_trade_pct"] for name, p in PROFILES.items()}


def assess_risk(decision, user=None):
    return assess_decision(decision, user)


def apply_risk_authority(decision):
    """The risk engine has the last word. A rejected setup becomes NO TRADE and keeps its details for transparency."""
    if decision.get("action") not in ("BUY", "SELL"):
        return decision
    risk = decision.get("risk") or {}

    if risk.get("status") == "rejected":
        reasons = risk.get("reasons") or ["The risk engine rejected the trade."]
        decision["setup_action"] = decision["action"]
        decision["rejected_plan"] = decision.get("trade_plan")
        decision["action"], decision["trade_plan"] = "NO TRADE", None
        decision["blockers"] = list(decision.get("blockers", [])) + [
            f"The risk engine rejected this trade: {r}" for r in reasons]
        decision["explanation"] = (
            f"NO TRADE on {decision['instrument']} ({decision['trade_timeframe']}): the "
            f"{decision['setup_action']} setup was rejected by the risk engine. " + " ".join(reasons))
    elif risk.get("status") == "reduced":
        note = " ".join(risk.get("notes") or ["The position size was reduced."])
        decision["warnings"] = list(decision.get("warnings", [])) + [f"Risk engine reduced the position size: {note}"]
    return decision