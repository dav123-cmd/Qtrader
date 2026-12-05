from market_data.models import Instrument
import logging

from ai_memory.services import refresh_summary

logger = logging.getLogger(__name__)
from .handlers import handle
from .models import Conversation, Message
from .parser import parse
from .responders import get_responder


def build_context(conversation):
    """What we remember within a conversation: the last instrument and decision discussed."""
    for message in conversation.messages.filter(role=Message.Role.ASSISTANT).order_by("-id")[:10]:
        if message.data.get("instrument"):
            return {"last_instrument": message.data["instrument"],
                    "last_decision_id": message.data.get("decision_id")}
    return {}


def _metadata(answer, responder):
    meta = {"kind": answer["kind"], "instrument": answer.get("instrument"),
            "decision_id": answer.get("decision_id")}
    if answer.get("instruments"):
        meta["instruments"] = answer["instruments"]
    info = getattr(responder, "info", None) or {}
    meta["responder"] = info.get("responder", responder.name)
    if info.get("fallback"):
        meta["fallback"] = info["fallback"]
    return meta


def respond(user, text, conversation=None):
    if conversation is None:
        conversation = Conversation.objects.create(user=user, title=text[:60])

    context = build_context(conversation)
    user_message = Message.objects.create(conversation=conversation, role=Message.Role.USER, content=text)

    catalog = list(Instrument.objects.filter(is_active=True).values_list("symbol", "name", "market"))
    parsed = parse(text, catalog)
    answer = handle(parsed, user, context)

    responder = get_responder()
    content = responder.render(answer, question=text, user=user)

    reply = Message.objects.create(
        conversation=conversation, role=Message.Role.ASSISTANT, content=content,
        intent=parsed.intent, data=_metadata(answer, responder),
    )
    conversation.save(update_fields=["updated_at"])
    try:
        refresh_summary(conversation)
    except Exception:  # memory must never break the chat
        logger.exception("Could not update the conversation summary")
    return {
        "conversation_id": conversation.id,
        "title": conversation.title,
        "user_message": {"id": user_message.id, "content": user_message.content,
                         "created_at": user_message.created_at.isoformat()},
        "reply": {"id": reply.id, "content": reply.content, "intent": reply.intent,
                  "data": reply.data, "created_at": reply.created_at.isoformat()},
    }