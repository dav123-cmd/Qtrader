from django.contrib import admin
from django.urls import path, include
from django.contrib import admin
from django.shortcuts import redirect
from django.urls import include, path, reverse
from accounts import views as account_views
from django.conf import settings
from dashboard import health, system_api
from trade_execution import views as execution_views

def admin_login_redirect(request, extra_context=None):
    # The admin's own login form would skip 2FA, so send people through the normal login flow.
    return redirect(f"{settings.LOGIN_URL}?next={request.GET.get('next', '/admin/')}")


admin.site.login = admin_login_redirect  # must run before admin.site.urls is used

urlpatterns = [
    path("accounts/verify/", account_views.verify_view, name="verify_2fa"),
    path("settings/", account_views.security_center, name="security_center"),
    path("api/security/", include("accounts.security_urls")),
    path("admin/", admin.site.urls),
    path("api/auth/", include("desktop_app.urls")),
    path("accounts/", include("accounts.urls")),
    path("api/dashboard/", include("dashboard.api_urls")),
    path("api/market-data/", include("market_data.urls")),
    path("api/technical-analysis/", include("technical_analysis.urls")),
    path("api/central-ai/", include("central_intelligence.urls")),
    path("api/chat/", include("ai_chatbot.urls")),
    path("api/memory/", include("ai_memory.urls")),
    path("api/scanner/", include("market_scanner.urls")),
    path("api/notifications/", include("notifications.urls")),
    path("api/strategies/", include("trading_strategies.urls")),
    path("api/risk/", include("risk_management.urls")),
    path("api/paper/", include("paper_trading.urls")),
    path("api/journal/", include("trading_journal.urls")),
    path("api/backtests/", include("backtesting.urls")),
    path("execution/", execution_views.execution_page, name="execution"),
    path("api/execution/", include("trade_execution.api_urls")),
    path("health/", health.live),
    path("health/ready/", health.ready),
    path("api/system/status/", system_api.system_status),
    path("api/bots/", include("trading_bots.urls")),
    path("", include("dashboard.urls")),
]