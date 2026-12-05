from django.urls import path
from . import api

urlpatterns = [
    path("", api.journal, name="journal"),
    path("<int:pk>/notes/", api.notes, name="journal-notes"),
]