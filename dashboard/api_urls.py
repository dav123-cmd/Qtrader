from django.urls import path

from dashboard import integrations_api
from . import api
from . import api, overview_api, performance_api
urlpatterns = [
    path("sample-chart/", api.sample_chart_data, name="sample-chart"),
     path("overview/", overview_api.overview, name="overview-data"),
    path("performance/", performance_api.performance, name="performance-data"),
        path("integrations/", integrations_api.integrations, name="integrations-data"),
    path("integrations/test/", integrations_api.integrations_test, name="integrations-test"),
]