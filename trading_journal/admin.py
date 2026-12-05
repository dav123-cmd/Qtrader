from django.contrib import admin

# Register your models here.
from django.contrib import admin
from .models import JournalEntry


@admin.register(JournalEntry)
class JournalEntryAdmin(admin.ModelAdmin):
    list_display = ("created_at", "user", "symbol", "side", "exit_reason", "pnl", "r_multiple")
    list_filter = ("exit_reason", "market", "side")