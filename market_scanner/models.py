from django.db import models

# Create your models here.
from django.conf import settings
from django.db import models


class ScanRun(models.Model):
    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="scan_runs")
    trigger = models.CharField(max_length=10, default="manual")  # manual or scheduled
    trade_timeframe = models.CharField(max_length=5, default="1h")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.RUNNING)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    instruments_total = models.PositiveIntegerField(default=0)
    screened = models.PositiveIntegerField(default=0)
    analysed = models.PositiveIntegerField(default=0)
    skipped = models.PositiveIntegerField(default=0)
    errors = models.PositiveIntegerField(default=0)
    params = models.JSONField(default=dict)
    error = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-started_at", "-id"]

    def __str__(self):
        return f"Scan #{self.pk} [{self.status}]"


class ScanResult(models.Model):
    class Status(models.TextChoices):
        SCREENED = "screened", "Screened"
        ANALYSED = "analysed", "Analysed"
        SKIPPED = "skipped", "Skipped"
        ERROR = "error", "Error"

    run = models.ForeignKey(ScanRun, on_delete=models.CASCADE, related_name="results")
    instrument = models.ForeignKey("market_data.Instrument", on_delete=models.CASCADE, related_name="scan_results")
    status = models.CharField(max_length=10, choices=Status.choices)
    rank = models.PositiveIntegerField(null=True, blank=True)
    prescreen_score = models.FloatField(null=True, blank=True)
    bias = models.CharField(max_length=8, blank=True)
    tags = models.JSONField(default=list)
    prescreen = models.JSONField(default=dict)
    decision = models.ForeignKey("central_intelligence.Decision", null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="scan_results")
    action = models.CharField(max_length=10, blank=True)
    evidence_score = models.FloatField(null=True, blank=True)
    detail = models.CharField(max_length=300, blank=True)  # why it was skipped, or the error

    class Meta:
        ordering = ["rank", "id"]

    def __str__(self):
        return f"{self.instrument.symbol} [{self.status}]"


class SignalOutcome(models.Model):
    """What happened to a scan's BUY or SELL signal afterwards. This is a forward test, not a position."""

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        TARGET_HIT = "target_hit", "Target hit"
        STOP_HIT = "stop_hit", "Stop hit"
        EXPIRED = "expired", "Expired"
        UNRESOLVABLE = "unresolvable", "Unresolvable"

    decision = models.OneToOneField("central_intelligence.Decision", on_delete=models.CASCADE,
                                    related_name="signal_outcome")
    status = models.CharField(max_length=14, choices=Status.choices, default=Status.OPEN)
    created_at = models.DateTimeField(auto_now_add=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    candles_checked = models.PositiveIntegerField(default=0)
    r_multiple = models.FloatField(null=True, blank=True)
    exit_price = models.FloatField(null=True, blank=True)
    detail = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"Signal {self.decision_id} [{self.status}]"