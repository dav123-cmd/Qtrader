from django.urls import path
from . import api

urlpatterns = [
    path("notes/", api.notes, name="memory-notes"),
    path("notes/<int:pk>/", api.note_detail, name="memory-note"),
]