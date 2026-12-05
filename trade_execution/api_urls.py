from django.urls import path

from . import api

urlpatterns = [
    path("connections/", api.connections),
    path("connections/<int:pk>/", api.connection_detail),
    path("connections/<int:pk>/sync/", api.connection_sync),
    path("connections/<int:pk>/mode/", api.connection_mode),
    path("connections/<int:pk>/snapshot/", api.connection_snapshot),
    path("connections/<int:pk>/orders/", api.submit),
    path("connections/<int:pk>/cancel-open/", api.cancel_open),
    path("orders/", api.orders_log),
]