from django.db import models

# Create your models here.
from django.db import models


class ModelVersion(models.Model):
    """One training attempt. Rejected attempts are kept on purpose: the number of attempts matters."""

    class Status(models.TextChoices):
        VALIDATED = "validated", "Validated"
        REJECTED = "rejected", "Rejected"
        RETIRED = "retired", "Retired"

    algorithm = models.CharField(max_length=20)
    side = models.CharField(max_length=5)
    status = models.CharField(max_length=10, choices=Status.choices)
    reason = models.CharField(max_length=300, blank=True)

    timeframe = models.CharField(max_length=5, default="1h")
    horizon = models.PositiveIntegerField(default=24)
    stop_mult = models.FloatField(default=1.5)
    target_rr = models.FloatField(default=2.0)
    cost_r = models.FloatField(default=0.05)
    threshold = models.FloatField(null=True, blank=True)
    base_rate = models.FloatField(null=True, blank=True)

    feature_columns = models.JSONField(default=list)
    instruments = models.JSONField(default=list)
    trained_through = models.DateTimeField(null=True, blank=True)
    holdout_start = models.DateTimeField(null=True, blank=True)
    holdout_end = models.DateTimeField(null=True, blank=True)
    dev_rows = models.PositiveIntegerField(default=0)
    holdout_rows = models.PositiveIntegerField(default=0)  # 0 means the hold-out was never looked at

    metrics = models.JSONField(default=dict)
    artifact_path = models.CharField(max_length=300, blank=True)
    artifact_sha256 = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"#{self.pk} {self.algorithm} {self.side} [{self.status}]"


class ModelCheck(models.Model):
    """One monitoring check of a validated model on data that arrived after its hold-out."""

    model_version = models.ForeignKey(ModelVersion, on_delete=models.CASCADE, related_name="checks")
    checked_at = models.DateTimeField(auto_now_add=True)
    rows = models.PositiveIntegerField(default=0)
    trades = models.PositiveIntegerField(default=0)
    auc = models.FloatField(null=True, blank=True)
    mean_r = models.FloatField(null=True, blank=True)
    t_stat = models.FloatField(null=True, blank=True)
    degraded = models.BooleanField(default=False)
    detail = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-checked_at", "-id"]