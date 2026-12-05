from django.urls import path
from . import api

urlpatterns = [
    path("", api.strategies, name="strategies"),
]