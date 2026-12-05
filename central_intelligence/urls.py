from django.urls import path
from . import api

urlpatterns = [
    path("decide/", api.decide, name="ci-decide"),
    path("decisions/", api.decisions, name="ci-decisions"),
    path("decisions/<int:pk>/report/", api.decision_report, name="ci-decision-report"),
    path("decisions/<int:pk>/", api.decision_detail, name="ci-decision-detail"),
]