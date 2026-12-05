from django.contrib import admin

# Register your models here.
from django.contrib import admin
from .models import PaperPosition, PaperSettings


@admin.register(PaperPosition)
class PaperPositionAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "instrument", "side", "status", "source", "pnl", "r_multiple", "created_at")
    list_filter = ("status", "source", "side")


@admin.register(PaperSettings)
class PaperSettingsAdmin(admin.ModelAdmin):
    list_display = ("user", "automation_enabled", "updated_at")