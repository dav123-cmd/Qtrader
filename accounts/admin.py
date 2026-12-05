
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import User, AuditLog


@admin.register(User)
class QTUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (
        ("Trading", {"fields": ("risk_profile", "trading_mode")}),
    )
    list_display = ("username", "email", "risk_profile", "trading_mode", "is_staff")


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "action", "user", "ip_address")
    list_filter = ("action",)
    readonly_fields = ("user", "action", "ip_address", "detail", "created_at")

    def has_add_permission(self, request):
        return False