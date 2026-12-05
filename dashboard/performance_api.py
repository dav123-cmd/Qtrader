from rest_framework.decorators import api_view
from rest_framework.response import Response

from .performance_data import build_performance


@api_view(["GET"])
def performance(request):
    return Response(build_performance(request.user))