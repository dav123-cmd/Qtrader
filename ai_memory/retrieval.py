from django.contrib.postgres.search import SearchQuery, SearchRank, SearchVector
from django.db.models import Count, Q

from ai_chatbot.models import Conversation, Message
from central_intelligence.models import Decision

from .models import ConversationSummary, MemoryNote
from .services import note_dict


def notes_for(user, symbol=None, limit=5):
    """General notes plus, when a symbol is given, notes tagged with that instrument."""
    notes = MemoryNote.objects.filter(user=user)
    if symbol:
        notes = notes.filter(Q(instrument=symbol) | Q(instrument=""))
    return [note_dict(n) for n in notes[:limit]]


def recent_conversations(user, window=None, symbol=None, limit=5):
    summaries = ConversationSummary.objects.filter(user=user)
    if window:
        summaries = summaries.filter(last_message_at__gte=window["start"], last_message_at__lt=window["end"])
    if symbol:
        summaries = summaries.filter(instruments__contains=[symbol])
    return [{"id": s.conversation_id, "date": s.last_message_at.date().isoformat(), "summary": s.summary}
            for s in summaries.order_by("-last_message_at")[:limit]]


def decisions_in(user, window=None, symbol=None, limit=5):
    decisions = Decision.objects.filter(user=user).select_related("instrument")
    if symbol:
        decisions = decisions.filter(instrument__symbol=symbol)
    if window:
        decisions = decisions.filter(created_at__gte=window["start"], created_at__lt=window["end"])
    return [{"created_at": d.created_at.isoformat(), "instrument": d.instrument.symbol,
             "trade_timeframe": d.trade_timeframe, "action": d.action,
             "evidence_score": d.evidence_score, "price": d.payload.get("price")}
            for d in decisions[:limit]]


def search_messages(user, words, window=None, limit=5):
    """Full-text search over what the user said, with stemming ('strategies' finds 'strategy')."""
    if not words:
        return []
    query = SearchQuery(words[0], config="english")
    for word in words[1:]:
        query = query | SearchQuery(word, config="english")
    messages = (Message.objects.filter(conversation__user=user, role="user")
                .annotate(rank=SearchRank(SearchVector("content", config="english"), query))
                .filter(rank__gt=0))
    if window:
        messages = messages.filter(created_at__gte=window["start"], created_at__lt=window["end"])
    return [{"date": m.created_at.date().isoformat(), "text": m.content[:160]}
            for m in messages.order_by("-rank", "-created_at")[:limit]]


def build_recall(user, symbol, window, topic):
    return {
        "conversations": recent_conversations(user, window, symbol),
        "notes": notes_for(user, symbol),
        "decisions": decisions_in(user, window, symbol),
        "snippets": search_messages(user, topic, window) if topic and not symbol else [],
    }


def usage_stats(user):
    """Plain counts from the user's own history. Nothing here is inferred."""
    decisions = Decision.objects.filter(user=user)
    by_instrument = (decisions.values("instrument__symbol").annotate(n=Count("id")).order_by("-n")[:3])
    by_timeframe = decisions.values("trade_timeframe").annotate(n=Count("id")).order_by("-n")[:3]
    return {
        "total_decisions": decisions.count(),
        "top_instruments": [(row["instrument__symbol"], row["n"]) for row in by_instrument],
        "top_timeframes": [(row["trade_timeframe"], row["n"]) for row in by_timeframe],
        "conversations": Conversation.objects.filter(user=user).count(),
    }