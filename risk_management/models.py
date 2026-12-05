from django.db import models

# Create your models here.
from django.conf import settings
from django.db import models


class RiskAccount(models.Model):
    """The virtual account the risk engine protects. Paper trading (Phase 12) will keep it up to date."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="risk_account")
    starting_equity = models.FloatField(default=10000.0)
    equity = models.FloatField(default=10000.0)
    peak_equity = models.FloatField(default=10000.0)
    day_start_equity = models.FloatField(default=10000.0)
    day = models.DateField()
    consecutive_losses = models.PositiveIntegerField(default=0)
    kill_switch = models.BooleanField(default=False)
    kill_reason = models.CharField(max_length=300, blank=True)
    kill_at = models.DateTimeField(null=True, blank=True)
    limit_overrides = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Risk account of {self.user} ({self.equity:,.2f})"