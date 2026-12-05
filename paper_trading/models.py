from django.db import models

# Create your models here.
from django.conf import settings
from django.db import models


class PaperSettings(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="paper_settings")
    automation_enabled = models.BooleanField(default=False)  # Mode B. Off until the user turns it on.
    updated_at = models.DateTimeField(auto_now=True)


class PaperPosition(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Awaiting approval"
        WORKING = "working", "Approved, waiting to fill"
        OPEN = "open", "Open"
        CLOSED = "closed", "Closed"
        REJECTED = "rejected", "Rejected"
        IGNORED = "ignored", "Ignored"
        EXPIRED = "expired", "Expired"
        CANCELLED = "cancelled", "Cancelled"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="paper_positions")
    decision = models.ForeignKey("central_intelligence.Decision", null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="paper_positions")
    instrument = models.ForeignKey("market_data.Instrument", on_delete=models.CASCADE, related_name="paper_positions")
    side = models.CharField(max_length=5)                      # long or short
    status = models.CharField(max_length=10, choices=Status.choices)
    source = models.CharField(max_length=10, default="manual")  # manual or scan

    planned_entry = models.FloatField()
    stop_loss = models.FloatField()
    take_profit = models.FloatField()
    units = models.FloatField()
    lots = models.FloatField(null=True, blank=True)
    planned_risk = models.FloatField()                         # USD at risk, from the risk engine
    evidence_score = models.FloatField(null=True, blank=True)
    signal_candle = models.DateTimeField()
    max_candles = models.PositiveIntegerField(default=24)
    spread_pct = models.FloatField(default=0.0)

    created_at = models.DateTimeField(auto_now_add=True)
    pending_until = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    fill_time = models.DateTimeField(null=True, blank=True)
    fill_price = models.FloatField(null=True, blank=True)
    open_price = models.FloatField(null=True, blank=True)      # the candle's open, before the spread
    exit_time = models.DateTimeField(null=True, blank=True)
    exit_price = models.FloatField(null=True, blank=True)
    exit_reason = models.CharField(max_length=10, blank=True)  # target, stop, timeout or manual
    pnl = models.FloatField(null=True, blank=True)
    r_multiple = models.FloatField(null=True, blank=True)
    spread_cost = models.FloatField(null=True, blank=True)
    bars_held = models.PositiveIntegerField(default=0)
    reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["user", "status"])]

    def __str__(self):
        return f"{self.side} {self.instrument.symbol} [{self.status}]"