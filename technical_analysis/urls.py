from django.urls import path
from . import api

urlpatterns = [
    path("analyze/", api.analyze, name="ta-analyze"),
    path("structure/", api.structure, name="ta-structure"),
    path("multi-timeframe/", api.multi_timeframe, name="ta-mtf"),
]

