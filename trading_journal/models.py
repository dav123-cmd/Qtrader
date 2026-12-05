from django.db import models

# Create your models here.
from django.conf import settings
from django.db import models


class JournalEntry(models.Model):
    """One closed paper trade, kept as it was at the time."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="journal_entries")
    position = models.OneToOneField("paper_trading.PaperPosition", on_delete=models.CASCADE, related_name="journal_entry")
    symbol = models.CharField(max_length=20)
    market = models.CharField(max_length=20)
    side = models.CharField(max_length=5)
    source = models.CharField(max_length=10)
    ai_action = models.CharField(max_length=10)
    evidence_score = models.FloatField(null=True, blank=True)
    entry_reason = models.TextField(blank=True)    # the central AI's explanation at the time
    exit_reason = models.CharField(max_length=10)
    entry_time = models.DateTimeField(null=True, blank=True)
    exit_time = models.DateTimeField(null=True, blank=True)
    entry_price = models.FloatField(null=True, blank=True)
    exit_price = models.FloatField(null=True, blank=True)
    stop_loss = models.FloatField()
    take_profit = models.FloatField()
    units = models.FloatField()
    lots = models.FloatField(null=True, blank=True)
    pnl = models.FloatField()
    r_multiple = models.FloatField(null=True, blank=True)
    spread_cost = models.FloatField(null=True, blank=True)
    bars_held = models.PositiveIntegerField(default=0)
    notes = models.TextField(blank=True)           # yours to write
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name_plural = "journal entries"

    def __str__(self):
        return f"{self.symbol} {self.side} {self.pnl:+.2f}"