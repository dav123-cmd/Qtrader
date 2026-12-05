from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import Conversation
from .service import respond

MAX_LENGTH = 500


@api_view(["POST"])
def send_message(request):
    text = str(request.data.get("text", "")).strip()
    if not text:
        return Response({"detail": "Type a message first."}, status=400)
    if len(text) > MAX_LENGTH:
        return Response({"detail": f"Messages can be at most {MAX_LENGTH} characters."}, status=400)

    conversation = None
    conversation_id = request.data.get("conversation_id")
    if conversation_id not in (None, ""):
        try:
            conversation = Conversation.objects.get(pk=int(conversation_id), user=request.user)
        except (ValueError, TypeError):
            return Response({"detail": "conversation_id must be a number."}, status=400)
        except Conversation.DoesNotExist:
            return Response({"detail": "Conversation not found."}, status=404)

    return Response(respond(request.user, text, conversation))


@api_view(["GET"])
def conversations(request):
    items = Conversation.objects.filter(user=request.user)[:30]
    return Response({"conversations": [
        {"id": c.id, "title": c.title, "updated_at": c.updated_at.isoformat()} for c in items
    ]})


@api_view(["GET"])
def conversation_detail(request, pk):
    try:
        conversation = Conversation.objects.get(pk=pk, user=request.user)
    except Conversation.DoesNotExist:
        return Response({"detail": "Conversation not found."}, status=404)
    return Response({
        "id": conversation.id,
        "title": conversation.title,
        "messages": [
            {"id": m.id, "role": m.role, "content": m.content, "intent": m.intent,"data": m.data,
             "created_at": m.created_at.isoformat()}
            for m in conversation.messages.all()
        ],
    })