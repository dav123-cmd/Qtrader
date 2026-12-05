from django.urls import path

from . import security_api as api

urlpatterns = [
    path("overview/", api.overview),
    path("2fa/setup/", api.tfa_setup),
    path("2fa/confirm/", api.tfa_confirm),
    path("2fa/disable/", api.tfa_disable),
    path("2fa/recovery/", api.tfa_recovery),
    path("sessions/", api.sessions_list),
    path("sessions/revoke-others/", api.sessions_revoke_others),
    path("sessions/<int:pk>/revoke/", api.session_revoke),
    path("password/", api.change_password),
    path("secrets/", api.secrets_view),
    path("secrets/<str:name>/", api.secret_detail),
    path("audit/", api.audit_list),
]