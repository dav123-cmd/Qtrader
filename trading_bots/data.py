from django.conf import settings
from .mirror import MIRROR_PHRASE, mirror_state
from .rules import effective_rules
from dashboard.performance_data import journal_section
from .pipeline import pipeline_state
ENABLE_PHRASE = "ENABLE PAPER AUTOMATION"


class BotError(ValueError):
    pass


def _iso(value):
    return value.isoformat() if value else None


def automation_enabled(user):
    from paper_trading.models import PaperSettings

    row = PaperSettings.objects.filter(user=user).first()
    return bool(row and row.automation_enabled)


def bots_state(user):
    from paper_trading.models import PaperPosition, PaperSettings
    from risk_management.models import RiskAccount
    from trading_strategies.models import StrategyVersion

    row = PaperSettings.objects.filter(user=user).first()
    account = RiskAccount.objects.filter(user=user).first()
    paper = getattr(settings, "PAPER", {})

    seen, validated = set(), []
    for v in StrategyVersion.objects.all():  # newest first
        key = (v.key, v.variant)
        if key in seen:
            continue
        seen.add(key)
        if v.status == "validated":
            validated.append({"name": v.name, "variant": v.variant, "holdout_trades": v.holdout_trades})

    journal = journal_section(user)
    scans = (PaperPosition.objects.filter(user=user, source="scan").select_related("instrument")
             .order_by("-created_at")[:25])
    
    return {        
        "bot_rules": effective_rules(user),
        "pipeline": pipeline_state(user),
        "mirror": mirror_state(user),
        "enable_phrase": ENABLE_PHRASE,
        "automation": {"enabled": bool(row and row.automation_enabled), "updated_at": _iso(row.updated_at if row else None)},
        "kill_switch": {"engaged": bool(account and account.kill_switch),
                        "reason": account.kill_reason if account else "",
                        "since": _iso(account.kill_at if account else None)},
        "rules": {"min_evidence": paper.get("MIN_EVIDENCE"), "pending_hours": paper.get("PENDING_HOURS"),
                  "fill_window_hours": paper.get("FILL_WINDOW_HOURS"), "max_candles": paper.get("MAX_CANDLES"),
                  "spread_pct": paper.get("SPREAD_PCT")},
        "loss_streak": account.consecutive_losses if account else 0,
        "validated_strategies": validated,
        "results": {"from_scans": journal["scan"], "manual": journal["manual"]},
        "activity": [{"id": p.pk, "symbol": p.instrument.symbol, "side": p.side, "status": p.status,
                      "planned_entry": p.planned_entry, "evidence_score": p.evidence_score, "pnl": p.pnl,
                      "exit_reason": p.exit_reason, "created_at": _iso(p.created_at)} for p in scans],
        "alpaca_automation": False,
    }


def change_automation(user, enabled, phrase="", code="", ip=None):
    from accounts import two_factor
    from paper_trading import service as paper_service
    from risk_management.models import RiskAccount

    if enabled not in (True, False):
        raise BotError("enabled must be true or false.")
    try:
        if not enabled:
            paper_service.set_automation(user, False, ip)
            from .models import BotRules
            BotRules.objects.filter(user=user).update(mirror_alpaca=False)  # no automation, no mirroring
            return
        account = RiskAccount.objects.filter(user=user).first()
        if account and account.kill_switch:
            raise BotError("The kill switch is engaged. Resume trading from the Risk page first.")
        if phrase != ENABLE_PHRASE:
            raise BotError(f"Type the phrase exactly: {ENABLE_PHRASE}")
        if not two_factor.is_enabled(user):
            raise BotError("Turn on two-factor authentication before enabling automation.")
        try:
            method = two_factor.verify_login_code(user, code)
        except two_factor.TwoFactorLocked as exc:
            raise BotError(str(exc)) from exc
        if method is None:
            raise BotError("That authenticator code is not correct.")
        paper_service.set_automation(user, True, ip)
    except paper_service.PaperError as exc:
        raise BotError(str(exc)) from exc


def change_mirror(user, enabled, connection_id=None, phrase="", code="", ip=None):
    from accounts import two_factor
    from accounts.audit import audit
    from risk_management.models import RiskAccount
    from trade_execution.models import BrokerConnection

    from .models import BotRules

    if enabled not in (True, False):
        raise BotError("enabled must be true or false.")
    row, _ = BotRules.objects.get_or_create(user=user)
    if not enabled:
        row.mirror_alpaca = False
        row.save(update_fields=["mirror_alpaca"])
        audit(user, "bot_mirror", "Alpaca mirror turned off", ip)
        return
    if not settings.BROKERS["ORDERS_ENABLED"]:
        raise BotError("Broker orders are switched off on the server (BROKER_ORDERS_ENABLED).")
    account = RiskAccount.objects.filter(user=user).first()
    if account and account.kill_switch:
        raise BotError("The kill switch is engaged. Resume trading from the Risk page first.")
    valid_id = isinstance(connection_id, int) and not isinstance(connection_id, bool)
    conn = BrokerConnection.objects.filter(pk=connection_id, user=user, enabled=True).first() if valid_id else None
    if conn is None:
        raise BotError("Choose one of your Alpaca connections.")
    if conn.mode != BrokerConnection.MODE_PAPER:
        raise BotError("That connection is read-only. Enable paper orders on the Trade Execution page first.")
    if phrase != MIRROR_PHRASE:
        raise BotError(f"Type the phrase exactly: {MIRROR_PHRASE}")
    if not two_factor.is_enabled(user):
        raise BotError("Turn on two-factor authentication before enabling the mirror.")
    try:
        method = two_factor.verify_login_code(user, code)
    except two_factor.TwoFactorLocked as exc:
        raise BotError(str(exc)) from exc
    if method is None:
        raise BotError("That authenticator code is not correct.")
    row.mirror_alpaca, row.mirror_connection = True, conn
    row.save(update_fields=["mirror_alpaca", "mirror_connection"])
    audit(user, "bot_mirror", f"Alpaca mirror turned on via {conn.label}", ip)