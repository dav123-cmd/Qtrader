from django.contrib import admin

# Register your models here.
from django.contrib import admin
from .models import ScanResult, ScanRun


class ScanResultInline(admin.TabularInline):
    model = ScanResult
    extra = 0
    can_delete = False
    fields = ("rank", "instrument", "status", "prescreen_score", "bias", "action", "evidence_score", "detail")
    readonly_fields = fields


@admin.register(ScanRun)
class ScanRunAdmin(admin.ModelAdmin):
    list_display = ("id", "status", "trigger", "started_at", "finished_at", "screened", "analysed", "skipped", "errors")
    list_filter = ("status", "trigger")
    inlines = [ScanResultInline]

from .models import SignalOutcome


@admin.register(SignalOutcome)
class SignalOutcomeAdmin(admin.ModelAdmin):
    list_display = ("decision", "status", "r_multiple", "candles_checked", "created_at", "resolved_at")
    list_filter = ("status",)