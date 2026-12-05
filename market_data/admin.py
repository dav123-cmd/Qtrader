from django.contrib import admin

# Register your models here.
from django.contrib import admin
from .models import Instrument, Candle, ProviderHealth


@admin.register(Instrument)
class InstrumentAdmin(admin.ModelAdmin):
    list_display = ("symbol", "name", "market", "is_active")
    list_filter = ("market", "is_active")
    search_fields = ("symbol", "name")


@admin.register(Candle)
class CandleAdmin(admin.ModelAdmin):
    list_display = ("instrument", "timeframe", "timestamp", "close", "source", "data_type")
    list_filter = ("timeframe", "source", "data_type")


@admin.register(ProviderHealth)
class ProviderHealthAdmin(admin.ModelAdmin):
    list_display = ("provider", "is_healthy", "consecutive_failures", "last_success", "last_checked")