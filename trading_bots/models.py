from django.db import models

# Create your models here.
from django.conf import settings
from django.db import models


class BotRules(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="bot_rules")
    min_evidence = models.FloatField(null=True, blank=True)
    max_open_auto = models.PositiveSmallIntegerField(default=3)
    allowed_markets = models.JSONField(default=list, blank=True)  # empty means all markets
    mirror_alpaca = models.BooleanField(default=False)
    mirror_connection = models.ForeignKey("trade_execution.BrokerConnection", null=True, blank=True,
                                          on_delete=models.SET_NULL, related_name="bot_rules")
    updated_at = models.DateTimeField(auto_now=True)

class BotDecisionLog(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="bot_decision_logs")
    scan_run_id = models.IntegerField(null=True, blank=True, db_index=True)
    symbol = models.CharField(max_length=20)
    action = models.CharField(max_length=10)
    evidence_score = models.FloatField(null=True, blank=True)
    outcome = models.CharField(max_length=20)  # order_placed, proposal_created or skipped
    reason = models.CharField(max_length=300, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]