from django.urls import path
from . import api

urlpatterns = [
    path("", api.overview, name="paper-overview"),
    path("propose/", api.propose, name="paper-propose"),
    path("close-all/", api.close_all, name="paper-close-all"),
    path("settings/", api.automation, name="paper-settings"),
    path("<int:pk>/approve/", api.approve, name="paper-approve"),
    path("<int:pk>/reject/", api.reject, name="paper-reject"),
    path("<int:pk>/ignore/", api.ignore, name="paper-ignore"),
    path("<int:pk>/cancel/", api.cancel, name="paper-cancel"),
    path("<int:pk>/close/", api.close, name="paper-close"),
]