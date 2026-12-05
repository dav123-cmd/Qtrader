from rest_framework.decorators import api_view
from rest_framework.response import Response

from .retrieval import notes_for
from .services import NoteError, add_note, delete_note, note_dict


@api_view(["GET", "POST"])
def notes(request):
    if request.method == "POST":
        try:
            note = add_note(request.user, str(request.data.get("text", "")),
                            instrument=str(request.data.get("instrument", "")).upper() or None)
        except NoteError as exc:
            return Response({"detail": str(exc)}, status=400)
        return Response(note_dict(note), status=201)
    return Response({"notes": notes_for(request.user, None, limit=200)})


@api_view(["DELETE"])
def note_detail(request, pk):
    try:
        delete_note(request.user, pk)
    except NoteError as exc:
        return Response({"detail": str(exc)}, status=404)
    return Response(status=204)