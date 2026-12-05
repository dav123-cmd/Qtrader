from django.contrib import admin

# Register your models here.
from django.contrib import admin
from .models import Conversation, Message


class MessageInline(admin.TabularInline):
    model = Message
    extra = 0
    readonly_fields = ("role", "content", "intent", "data", "created_at")
    can_delete = False


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    list_display = ("title", "user", "updated_at")
    inlines = [MessageInline]

from .models import LlmCall


@admin.register(LlmCall)
class LlmCallAdmin(admin.ModelAdmin):
    list_display = ("created_at", "user", "kind", "model", "outcome", "input_tokens", "output_tokens", "latency_ms")
    list_filter = ("outcome", "model", "kind")
    readonly_fields = [f.name for f in LlmCall._meta.fields]

    def has_add_permission(self, request):
        return False