from django.urls import path

from . import api

urlpatterns = [
    path("", api.state),
    path("automation/", api.automation),
    path("rules/", api.bot_rules),
    path("mirror/", api.mirror),
]