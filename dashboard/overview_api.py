from rest_framework.decorators import api_view
from rest_framework.response import Response

from .overview_data import build_overview


@api_view(["GET"])
def overview(request):
    return Response(build_overview(request.user))