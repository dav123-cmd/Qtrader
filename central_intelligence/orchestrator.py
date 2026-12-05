from datetime import datetime, timezone
from decimal import Decimal
from .report import build_report, render_text
from .decision import decide
from .evidence import gather_evidence
from .models import Decision
from .risk import apply_risk_authority, assess_risk


def _decimal(value):
    return None if value is None else Decimal(str(round(value, 8)))


class CentralIntelligence:
    """Single entry point: evidence -> decision -> risk assessment -> saved record."""

    def analyze(self, instrument, trade_timeframe="1h", user=None, persist=True, config=None, now=None):
        now = now or datetime.now(timezone.utc)
        evidence = gather_evidence(instrument, trade_timeframe, now=now)
        decision = decide(evidence, config, now=now)
        decision["risk"] = assess_risk(decision, user)
        apply_risk_authority(decision)
        decision["report"] = build_report(decision, evidence)
        decision["report_text"] = render_text(decision["report"])

        if persist:
            plan = decision["trade_plan"] or {}
            record = Decision.objects.create(
                user=user if getattr(user, "is_authenticated", False) else None,
                instrument=instrument,
                trade_timeframe=trade_timeframe,
                action=decision["action"],
                evidence_score=decision["evidence"]["score"],
                entry_price=_decimal(plan.get("entry")),
                stop_loss=_decimal(plan.get("stop_loss")),
                take_profit=_decimal(plan.get("take_profit")),
                risk_reward=plan.get("risk_reward"),
                data_type=decision["data"]["data_type"],
                payload=decision,
            )
            decision["id"] = record.id
            decision["created_at"] = record.created_at.isoformat()
        return decision