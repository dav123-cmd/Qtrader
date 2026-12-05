from django.http import JsonResponse

from .status import check_cache, check_database


def live(request):
    return JsonResponse({"status": "ok"})


def ready(request):
    checks = {"database": check_database(), "cache": check_cache()}
    ok = all(checks.values())
    return JsonResponse({"status": "ok" if ok else "degraded", "checks": checks}, status=200 if ok else 503)