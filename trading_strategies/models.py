from django.db import models

# Create your models here.
from django.db import models


class StrategyVersion(models.Model):
    """One evaluation of one strategy variant. Rejected attempts are kept: the number of attempts matters."""

    class Status(models.TextChoices):
        VALIDATED = "validated", "Validated"
        REJECTED = "rejected", "Rejected"
        RETIRED = "retired", "Retired"

    key = models.CharField(max_length=30)
    variant = models.CharField(max_length=20)
    name = models.CharField(max_length=60)
    status = models.CharField(max_length=10, choices=Status.choices)
    reason = models.CharField(max_length=300, blank=True)
    params = models.JSONField(default=dict)
    stop_mult = models.FloatField()
    target_rr = models.FloatField()
    horizon = models.PositiveIntegerField()
    cost_r = models.FloatField(default=0.05)
    instruments = models.JSONField(default=list)
    holdout_start = models.DateTimeField(null=True, blank=True)
    dev_trades = models.PositiveIntegerField(default=0)
    holdout_trades = models.PositiveIntegerField(default=0)  # 0 means the hold-out was not used
    metrics = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.name} ({self.variant}) [{self.status}]"