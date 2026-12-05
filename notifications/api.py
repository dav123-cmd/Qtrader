from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import KINDS, Notification
from .service import get_preferences


def _dict(n):
    return {"id": n.id, "kind": n.kind, "severity": n.severity, "title": n.title, "body": n.body,
            "data": n.data, "created_at": n.created_at.isoformat(), "read": n.read_at is not None}


@api_view(["GET"])
def notifications(request):
    mine = Notification.objects.filter(user=request.user)
    unread = mine.filter(read_at__isnull=True)
    try:
        limit = max(1, min(int(request.query_params.get("limit", 20)), 100))
    except ValueError:
        return Response({"detail": "limit must be a whole number."}, status=400)
    rows = unread if request.query_params.get("unread") else mine
    return Response({"unread_count": unread.count(), "notifications": [_dict(n) for n in rows[:limit]]})


@api_view(["POST"])
def mark_read(request, pk):
    updated = Notification.objects.filter(pk=pk, user=request.user, read_at__isnull=True).update(read_at=timezone.now())
    if not updated and not Notification.objects.filter(pk=pk, user=request.user).exists():
        return Response({"detail": "Notification not found."}, status=404)
    return Response({"ok": True})


@api_view(["POST"])
def mark_all_read(request):
    count = Notification.objects.filter(user=request.user, read_at__isnull=True).update(read_at=timezone.now())
    return Response({"marked": count})


@api_view(["GET", "PUT"])
def preferences(request):
    prefs = get_preferences(request.user)
    if request.method == "PUT":
        muted = request.data.get("muted_kinds", prefs.muted_kinds)
        if not isinstance(muted, list) or any(k not in KINDS for k in muted):
            return Response({"detail": f"muted_kinds must be a list drawn from: {', '.join(KINDS)}"}, status=400)
        email = request.data.get("email_enabled", prefs.email_enabled)
        if not isinstance(email, bool):
            return Response({"detail": "email_enabled must be true or false."}, status=400)
        prefs.muted_kinds, prefs.email_enabled = muted, email
        prefs.save()
    return Response({"muted_kinds": prefs.muted_kinds, "email_enabled": prefs.email_enabled, "kinds": list(KINDS)})