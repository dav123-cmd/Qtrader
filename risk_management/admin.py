from django.contrib import admin

# Register your models here.
from django.contrib import admin
from .models import RiskAccount


@admin.register(RiskAccount)
class RiskAccountAdmin(admin.ModelAdmin):
    list_display = ("user", "equity", "peak_equity", "consecutive_losses", "kill_switch", "updated_at")