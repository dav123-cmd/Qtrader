from django.contrib import admin

# Register your models here.
from django.contrib import admin
from .models import BacktestRun


@admin.register(BacktestRun)
class BacktestRunAdmin(admin.ModelAdmin):
    list_display = ("id", "kind", "strategy", "status", "user", "created_at", "finished_at")
    list_filter = ("kind", "status", "strategy")