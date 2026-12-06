from datetime import timedelta
from trading_strategies.service import latest_versions, strategy_view
from django.utils import timezone
from ai_memory.retrieval import build_recall, notes_for, usage_stats
from ai_memory.services import add_note, delete_note, note_dict
from central_intelligence.evidence import TIMEFRAME_SETS
from central_intelligence.models import Decision
from central_intelligence.orchestrator import CentralIntelligence
from central_intelligence.risk import RISK_PER_TRADE_PCT
from market_data.constants import Timeframe
from market_data.models import Instrument
from market_data.providers.base import ProviderError
from technical_analysis.services import multi_timeframe_for_instrument
from risk_management.service import engage_kill_switch, risk_overview
from .calculations import position_size
from paper_trading.service import overview as paper_overview, position_dict, propose
from trading_journal.service import summary as journal_summary
RECENT_MINUTES = 30  # an explanation reuses a decision made within this window

def _paper_trade(parsed, user, context):
    decision_id = context.get("last_decision_id")
    decision = (Decision.objects.filter(pk=decision_id, user=user).select_related("instrument").first()
                if decision_id else None)
    if decision is None:
        return {"kind": "clarify", "message": "Analyse an instrument first, then say \"paper trade this\"."}
    position = propose(user, decision)  # a refusal (risk engine, duplicate) comes back as an error message
    return {"kind": "paper_proposal", "instrument": decision.instrument.symbol, "decision_id": decision.id,
            "position": position_dict(position)}

def _positions(parsed, user, context):
    return {"kind": "positions", "overview": paper_overview(user)}


def _journal_summary(parsed, user, context):
    return {"kind": "journal_summary", "all": journal_summary(user, "all"), "week": journal_summary(user, "week")}



def _emergency_stop(parsed, user, context):
    return {"kind": "emergency_stop", "newly_engaged": engage_kill_switch(user, "Emergency stop requested in the chatbot.")}


def _risk_status(parsed, user, context):
    return {"kind": "risk_status", "overview": risk_overview(user)}

def _need_instrument():
    return {"kind": "clarify",
            "message": "Which instrument do you mean? For example: \"Analyse EUR/USD\" or \"Analyse Bitcoin\"."}


def _target(parsed, context):
    if parsed.instruments:
        return parsed.instruments[0]
    return context.get("last_instrument")


def _timeframe(parsed):
    if parsed.timeframe:
        return parsed.timeframe, None
    if parsed.unsupported_timeframe:
        return "1h", (f"I can analyse trades on 15m, 1h and 4h, so I used 1h "
                      f"instead of {parsed.unsupported_timeframe}.")
    return "1h", None


def _run(user, symbol, timeframe):
    instrument = Instrument.objects.get(symbol=symbol, is_active=True)
    return CentralIntelligence().analyze(instrument, timeframe, user=user)


def _analyse(parsed, user, context):
    symbol = _target(parsed, context)
    if not symbol:
        return _need_instrument()
    timeframe, note = _timeframe(parsed)
    decision = _run(user, symbol, timeframe)
    return {"kind": "analysis", "instrument": symbol, "decision": decision,
            "decision_id": decision.get("id"), "timeframe_note": note,
            "notes": notes_for(user, symbol, limit=3)}  # shown for information only, never used to decide

def _mtf(parsed, user, context):
    symbol = _target(parsed, context)
    if not symbol:
        return _need_instrument()
    instrument = Instrument.objects.get(symbol=symbol, is_active=True)
    timeframes = [Timeframe(t) for t in TIMEFRAME_SETS["1h"]]
    return {"kind": "mtf", "instrument": symbol,
            "mtf": multi_timeframe_for_instrument(instrument, timeframes)}


def _explain(parsed, user, context):
    symbol = _target(parsed, context)
    if not symbol:
        return _need_instrument()
    since = timezone.now() - timedelta(minutes=RECENT_MINUTES)
    record = Decision.objects.filter(user=user, instrument__symbol=symbol, created_at__gte=since).first()
    if record:
        decision = dict(record.payload)
        decision["id"] = record.id
    else:
        decision = _run(user, symbol, "1h")
    return {"kind": "explain", "instrument": symbol, "decision": decision,
            "decision_id": decision.get("id")}


def _compare(parsed, user, context):
    items = []
    for symbol in parsed.instruments[:2]:
        try:
            items.append({"instrument": symbol, "decision": _run(user, symbol, "1h")})
        except (ProviderError, ValueError, Instrument.DoesNotExist) as exc:
            items.append({"instrument": symbol, "error": str(exc)})
    return {"kind": "compare", "instrument": parsed.instruments[0],
            "instruments": parsed.instruments[:2], "items": items}


def _recent(parsed, user, context):
    records = Decision.objects.filter(user=user).select_related("instrument")[:5]
    items = [{"created_at": d.created_at.isoformat(), "instrument": d.instrument.symbol,
              "trade_timeframe": d.trade_timeframe, "action": d.action,
              "evidence_score": d.evidence_score} for d in records]
    return {"kind": "recent", "items": items}


def _position_size(parsed, user, context):
    n = parsed.numbers
    symbol = _target(parsed, context)
    missing = []
    if not symbol:
        missing.append("the instrument (for example EURUSD)")
    if "balance" not in n:
        missing.append("your account balance (for example: balance 10000)")
    if "entry" not in n:
        missing.append("the entry price (for example: entry 1.0850)")
    if "stop" not in n:
        missing.append("the stop-loss price (for example: stop 1.0820)")
    if missing:
        return {"kind": "position_size_missing", "missing": missing}

    risk_defaulted = "risk_pct" not in n
    risk_pct = n.get("risk_pct") or RISK_PER_TRADE_PCT.get(getattr(user, "risk_profile", None), 0.5)
    instrument = Instrument.objects.get(symbol=symbol, is_active=True)
    result = position_size(symbol, instrument.market, n["balance"], risk_pct, n["entry"], n["stop"])
    return {"kind": "position_size", "instrument": symbol, "result": result,
            "inputs": {"balance": n["balance"], "risk_pct": risk_pct, "entry": n["entry"], "stop": n["stop"]},
            "risk_defaulted": risk_defaulted}



def _remember(parsed, user, context):
    symbol = parsed.instruments[0] if parsed.instruments else None
    return {"kind": "remembered", "note": note_dict(add_note(user, parsed.note_text, instrument=symbol))}


def _forget(parsed, user, context):
    delete_note(user, parsed.note_id)
    return {"kind": "forgotten", "note_id": parsed.note_id}


def _memory_show(parsed, user, context):
    profile = getattr(user, "risk_profile", None) or "conservative"
    return {"kind": "memory_show", "notes": notes_for(user, None, limit=20), "stats": usage_stats(user),
            "risk_profile": profile, "risk_pct": RISK_PER_TRADE_PCT.get(profile, 0.5)}


def _recall(parsed, user, context):
    symbol = parsed.instruments[0] if parsed.instruments else None
    answer = {"kind": "recall", "instrument": symbol,
              "window_label": parsed.window["label"] if parsed.window else None,
              "topic_words": parsed.topic_words}
    answer.update(build_recall(user, symbol, parsed.window, parsed.topic_words))  # read before any new analysis

    if parsed.continue_requested and symbol:
        try:
            fresh = _run(user, symbol, "1h")
            answer["now"] = {"decision": fresh}
            answer["decision_id"] = fresh.get("id")
        except (ProviderError, ValueError) as exc:
            answer["now_error"] = str(exc)
    return answer



def _strategy_report(parsed, user, context):
    items = []
    for v in latest_versions():
        dev = (v.metrics or {}).get("dev") or {}
        items.append({"name": v.name, "variant": v.variant, "status": v.status, "reason": v.reason,
                      "dev_trades": v.dev_trades, "holdout_trades": v.holdout_trades,
                      "hit_rate": dev.get("hit_rate"), "break_even": dev.get("break_even_hit_rate"),
                      "mean_r": dev.get("mean_r"), "t_stat": dev.get("t_stat")})
    return {"kind": "strategy_report", "items": items}


def _strategy_fit(parsed, user, context):
    symbol = parsed.instruments[0]
    instrument = Instrument.objects.get(symbol=symbol, is_active=True)
    view = strategy_view(instrument, "1h")
    if view is None:
        return {"kind": "clarify", "message": f"I cannot assess strategy fit for {symbol} right now. "
                                              "It needs at least 250 real 1h candles."}
    return {"kind": "strategy_fit", "instrument": symbol, "view": view}



def _unavailable(feature, planned, alternative):
    def handler(parsed, user, context):
        return {"kind": "unavailable", "feature": feature, "planned": planned, "alternative": alternative}
    return handler


def _help(parsed, user, context):
    # Unrecognised text right after a decision becomes a follow-up question about that decision
    if parsed.intent == "unknown" and context.get("last_decision_id"):
        record = Decision.objects.filter(pk=context["last_decision_id"], user=user).select_related("instrument").first()
        if record:
            decision = dict(record.payload)
            decision["id"] = record.id
            return {"kind": "followup", "instrument": record.instrument.symbol, "question": parsed.text,
                    "decision": decision, "decision_id": record.id}
    return {"kind": "help", "unknown": parsed.intent == "unknown"}

HANDLERS = {
    "analyse": _analyse,
    "mtf": _mtf,
    "explain": _explain,
    "compare": _compare,
    "recent_decisions": _recent,
    "position_size": _position_size,
    "help": _help,
    "unknown": _help,
    "scan": _unavailable(
        "Scanning a whole market for opportunities", "Phase 9 (market scanner)",
        "For now, ask me to analyse an instrument, or compare two, for example \"Compare Gold and Silver\"."),

    "review": _unavailable(
        "Analysing your repeated mistakes and ranking your strategies from your own trades",
        "a later phase, once the journal holds enough trades",
        "Ask \"Show my journal\" for your paper trading results so far."),
    
    "sentiment": _unavailable(
        "Market sentiment", "a later phase (the news and sentiment engine is not built yet)",
        "I can show each market's technical bias with \"Analyse <instrument> using multiple timeframes\"."),
        "remember": _remember,
    "forget": _forget,
    "memory_show": _memory_show,
    "memory_recall": _recall,
    "strategy_report": _strategy_report,
    "strategy_fit": _strategy_fit,

    "emergency_stop": _emergency_stop,
    "risk_status": _risk_status,
    "paper_trade": _paper_trade,
    "positions": _positions,
    "journal_summary": _journal_summary
}


def handle(parsed, user, context):
    handler = HANDLERS.get(parsed.intent, _help)
    try:
        return handler(parsed, user, context)
    except Instrument.DoesNotExist:
        return {"kind": "error", "message": "I could not find that instrument."}
    except (ProviderError, ValueError) as exc:  # includes the position-size CalculationError
        return {"kind": "error", "message": f"I could not complete that: {exc}"}