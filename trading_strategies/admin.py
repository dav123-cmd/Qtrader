from django.contrib import admin

# Register your models here.
from django.contrib import admin
from .models import StrategyVersion


@admin.register(StrategyVersion)
class StrategyVersionAdmin(admin.ModelAdmin):
    list_display = ("created_at", "name", "variant", "status", "dev_trades", "holdout_trades")
    list_filter = ("status", "key", "variant")
    readonly_fields = [f.name for f in StrategyVersion._meta.fields]