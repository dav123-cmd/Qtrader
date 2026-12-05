from rest_framework.decorators import api_view
from rest_framework.response import Response

from . import status


@api_view(["GET"])
def system_status(request):
    return Response(status.system_status())