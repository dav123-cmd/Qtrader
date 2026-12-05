from django.contrib import admin

# Register your models here.
from django.contrib import admin
from .models import Decision


@admin.register(Decision)
class DecisionAdmin(admin.ModelAdmin):
    list_display = ("created_at", "instrument", "trade_timeframe", "action", "evidence_score", "risk_reward")
    list_filter = ("action", "trade_timeframe")
    readonly_fields = [f.name for f in Decision._meta.fields]

    def has_add_permission(self, request):
        return False