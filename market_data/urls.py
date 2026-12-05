from django.urls import path
from . import api

urlpatterns = [
    path("instruments/", api.instruments, name="md-instruments"),
    path("candles/", api.candles, name="md-candles"),
    path("quote/", api.quote, name="md-quote"),
]