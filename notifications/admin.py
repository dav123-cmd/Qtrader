from django.contrib import admin

# Register your models here.
from django.contrib import admin
from .models import Notification, NotificationPreference


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("created_at", "user", "kind", "severity", "title", "read_at")
    list_filter = ("kind", "severity")


@admin.register(NotificationPreference)
class NotificationPreferenceAdmin(admin.ModelAdmin):
    list_display = ("user", "muted_kinds", "email_enabled")