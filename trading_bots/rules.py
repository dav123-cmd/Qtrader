from django.conf import settings

ALL_MARKETS = ["forex", "crypto", "stocks", "commodities", "indices"]
DEFAULT_MAX_OPEN = 3
HARD_MAX_OPEN = 10
ACTIVE = ("pending", "working", "open")


class RulesError(ValueError):
    pass


def global_min_evidence():
    return float(getattr(settings, "PAPER", {}).get("MIN_EVIDENCE", 0.70))


def effective_rules(user):
    """The bot can only be stricter than the server-wide minimum, never looser."""
    from .models import BotRules

    row = BotRules.objects.filter(user=user).first()
    floor = global_min_evidence()
    chosen = row.min_evidence if row and row.min_evidence is not None else floor
    markets = [m for m in (row.allowed_markets if row else []) if m in ALL_MARKETS] or list(ALL_MARKETS)
    return {
        "min_evidence": max(floor, chosen), "floor_min_evidence": floor,
        "max_open_auto": row.max_open_auto if row else DEFAULT_MAX_OPEN,
        "hard_max_open": HARD_MAX_OPEN, "allowed_markets": markets, "all_markets": ALL_MARKETS,
    }


def automation_gate(user, instrument, evidence_score):
    from paper_trading.models import PaperPosition

    rules = effective_rules(user)
    if evidence_score is None or evidence_score < rules["min_evidence"]:
        return False, "below the bot's minimum evidence score"
    if instrument.market not in rules["allowed_markets"]:
        return False, "market not allowed for the bot"
    active = PaperPosition.objects.filter(user=user, source="scan", status__in=ACTIVE).count()
    if active >= rules["max_open_auto"]:
        return False, "too many active bot positions"
    return True, ""


def update_rules(user, data, ip=None):
    from accounts.audit import audit
    from .models import BotRules

    floor = global_min_evidence()
    min_evidence = data.get("min_evidence")
    if min_evidence is not None:
        if isinstance(min_evidence, bool) or not isinstance(min_evidence, (int, float)):
            raise RulesError("min_evidence must be a number.")
        if not floor <= min_evidence <= 1.0:
            raise RulesError(f"min_evidence must be between {floor:.2f} and 1.00.")
    max_open = data.get("max_open_auto", DEFAULT_MAX_OPEN)
    if isinstance(max_open, bool) or not isinstance(max_open, int) or not 1 <= max_open <= HARD_MAX_OPEN:
        raise RulesError(f"max_open_auto must be a whole number from 1 to {HARD_MAX_OPEN}.")
    markets = data.get("allowed_markets", [])
    if not isinstance(markets, list) or any(m not in ALL_MARKETS for m in markets):
        raise RulesError("allowed_markets must be a list of known markets.")
    markets = sorted(set(markets))
    row, _ = BotRules.objects.update_or_create(user=user, defaults={
        "min_evidence": min_evidence, "max_open_auto": max_open, "allowed_markets": markets})
    audit(user, "bot_rules", f"min_evidence={min_evidence}, max_open={max_open}, markets={markets or 'all'}", ip)
    return row