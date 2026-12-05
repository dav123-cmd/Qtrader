from django.urls import path
from . import api

urlpatterns = [
    path("", api.runs, name="backtests"),
    path("strategies/", api.strategies, name="backtest-strategies"),
    path("<int:pk>/", api.detail, name="backtest-detail"),
]