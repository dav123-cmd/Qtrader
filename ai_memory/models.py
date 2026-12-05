from django.db import models

# Create your models here.
from django.conf import settings
from django.db import models


class MemoryNote(models.Model):
    """Something the user explicitly asked to be remembered."""

    class Kind(models.TextChoices):
        PREFERENCE = "preference", "Preference"
        STRATEGY = "strategy", "Strategy"
        NOTE = "note", "Note"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memory_notes")
    kind = models.CharField(max_length=12, choices=Kind.choices, default=Kind.NOTE)
    text = models.CharField(max_length=500)
    instrument = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"#{self.pk} {self.kind}: {self.text[:40]}"


class ConversationSummary(models.Model):
    """A rule-generated summary of one conversation, kept up to date after every reply."""

    conversation = models.OneToOneField("ai_chatbot.Conversation", on_delete=models.CASCADE,
                                        related_name="memory_summary")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="conversation_summaries")
    summary = models.TextField()
    instruments = models.JSONField(default=list)
    decision_ids = models.JSONField(default=list)
    message_count = models.PositiveIntegerField(default=0)
    last_message_at = models.DateTimeField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-last_message_at"]

    def __str__(self):
        return f"Conversation {self.conversation_id}: {self.summary[:50]}"