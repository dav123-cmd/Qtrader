from django.urls import path
from . import api

urlpatterns = [
    path("", api.overview, name="risk-overview"),
    path("emergency-stop/", api.emergency_stop, name="risk-emergency-stop"),
    path("resume/", api.resume, name="risk-resume"),
    path("reset-streak/", api.reset_streak, name="risk-reset-streak"),
    path("account/", api.account, name="risk-account"),
    path("limits/", api.limits, name="risk-limits"),
]