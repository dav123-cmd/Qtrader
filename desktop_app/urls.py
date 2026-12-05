from django.urls import path

from . import api

urlpatterns = [
    path("login/", api.login_view),
    path("verify/", api.verify_view),
    path("logout/", api.logout_view),
    path("me/", api.me_view),
]