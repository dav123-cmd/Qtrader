from django.urls import path
from . import api

urlpatterns = [
    path("", api.notifications, name="notifications"),
    path("read-all/", api.mark_all_read, name="notifications-read-all"),
    path("preferences/", api.preferences, name="notifications-preferences"),
    path("<int:pk>/read/", api.mark_read, name="notification-read"),
]