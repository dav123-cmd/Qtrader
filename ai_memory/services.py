import re

from central_intelligence.models import Decision

from .models import ConversationSummary, MemoryNote

MAX_NOTE_LENGTH = 500
MAX_NOTES = 200


class NoteError(ValueError):
    pass


def classify_note(text):
    lower = text.lower()
    if re.search(r"\b(strategy|swing|scalp\w*|day trad\w*|position trad\w*|trend[- ]follow\w*|"
                 r"breakouts?|mean reversion|grid)\b", lower):
        return MemoryNote.Kind.STRATEGY
    if re.search(r"\b(prefer\w*|always|never|i like|i don't like|i do not like|avoid)\b", lower):
        return MemoryNote.Kind.PREFERENCE
    return MemoryNote.Kind.NOTE


def note_dict(note):
    return {"id": note.id, "kind": note.kind, "text": note.text,
            "instrument": note.instrument, "created_at": note.created_at.isoformat()}


def add_note(user, text, instrument=None):
    text = " ".join((text or "").split())
    if not text:
        raise NoteError("There is nothing to remember. Try: Remember that I prefer swing trading EUR/USD on the 4h")
    if len(text) > MAX_NOTE_LENGTH:
        raise NoteError(f"Notes can be at most {MAX_NOTE_LENGTH} characters.")
    if MemoryNote.objects.filter(user=user).count() >= MAX_NOTES:
        raise NoteError(f"You have reached the limit of {MAX_NOTES} notes. Delete some first.")
    return MemoryNote.objects.create(user=user, kind=classify_note(text), text=text, instrument=instrument or "")


def delete_note(user, note_id):
    deleted, _ = MemoryNote.objects.filter(pk=note_id, user=user).delete()
    if not deleted:
        raise NoteError(f"I could not find note #{note_id}.")


def refresh_summary(conversation):
    """Rebuild the rule-based summary of a conversation from what the assistant actually did."""
    messages = list(conversation.messages.all())
    assistant = [m for m in messages if m.role == "assistant"]
    wanted = [m.data.get("decision_id") for m in assistant if m.data.get("decision_id")]
    decisions = {d.id: d for d in Decision.objects.filter(id__in=wanted)}

    parts, instruments, decision_ids = [], [], []
    for message in assistant:
        data = message.data
        kind, symbol = data.get("kind"), data.get("instrument")
        decision = decisions.get(data.get("decision_id"))
        phrase = None
        if kind == "analysis":
            phrase = (f"analysed {symbol} on {decision.trade_timeframe} ({decision.action})"
                      if decision else f"analysed {symbol}")
        elif kind == "explain":
            phrase = f"asked why for {symbol}"
        elif kind == "mtf":
            phrase = f"reviewed {symbol} across timeframes"
        elif kind == "compare":
            phrase = "compared " + " and ".join(data.get("instruments", [symbol]))
        elif kind == "position_size":
            phrase = f"calculated a position size for {symbol}"
        elif kind == "followup":
            phrase = f"asked a follow-up about {symbol}"
        elif kind == "remembered":
            phrase = "saved a note"
        elif kind == "recall":
            phrase = "looked back at earlier discussions"
        elif kind == "memory_show":
            phrase = "reviewed saved notes"
        if phrase and phrase not in parts:
            parts.append(phrase)

        for item in ([symbol] if symbol else []) + data.get("instruments", []):
            if item not in instruments:
                instruments.append(item)
        if data.get("decision_id") and data["decision_id"] not in decision_ids:
            decision_ids.append(data["decision_id"])

    if parts:
        joined = "; ".join(parts)
        summary = joined[0].upper() + joined[1:] + "."
    else:
        summary = "General chat."

    last_at = messages[-1].created_at if messages else conversation.updated_at
    ConversationSummary.objects.update_or_create(
        conversation=conversation,
        defaults={"user": conversation.user, "summary": summary, "instruments": instruments,
                  "decision_ids": decision_ids, "message_count": len(messages), "last_message_at": last_at},
    )