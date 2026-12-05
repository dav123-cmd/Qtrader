from django.urls import path
from . import api

urlpatterns = [
    path("latest/", api.latest, name="scanner-latest"),
    path("runs/", api.runs, name="scanner-runs"),
    path("run/", api.run, name="scanner-run"),
    path("signals/", api.signals, name="scanner-signals"),
]