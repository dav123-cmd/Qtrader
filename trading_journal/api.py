from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import JournalEntry
from .service import entry_dict, summary


@api_view(["GET"])
def journal(request):
    period = request.query_params.get("period", "all")
    if period not in ("week", "month", "all"):
        return Response({"detail": "period must be week, month or all."}, status=400)
    try:
        limit = max(1, min(int(request.query_params.get("limit", 50)), 200))
    except ValueError:
        return Response({"detail": "limit must be a whole number."}, status=400)
    entries = JournalEntry.objects.filter(user=request.user)[:limit]
    return Response({"summary": summary(request.user, period), "entries": [entry_dict(e) for e in entries]})


@api_view(["PUT"])
def notes(request, pk):
    entry = JournalEntry.objects.filter(pk=pk, user=request.user).first()
    if entry is None:
        return Response({"detail": "Entry not found."}, status=404)
    text = request.data.get("notes")
    if not isinstance(text, str) or len(text) > 1000:
        return Response({"detail": "notes must be text of at most 1000 characters."}, status=400)
    entry.notes = text
    entry.save(update_fields=["notes"])
    return Response(entry_dict(entry))