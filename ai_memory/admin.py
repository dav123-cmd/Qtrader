from django.contrib import admin

# Register your models here.
from django.contrib import admin
from .models import ConversationSummary, MemoryNote


@admin.register(MemoryNote)
class MemoryNoteAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "kind", "instrument", "text", "created_at")
    list_filter = ("kind",)


@admin.register(ConversationSummary)
class ConversationSummaryAdmin(admin.ModelAdmin):
    list_display = ("conversation", "user", "summary", "last_message_at")
    readonly_fields = [f.name for f in ConversationSummary._meta.fields]