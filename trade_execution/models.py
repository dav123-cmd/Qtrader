from django.db import models

# Create your models here.
import uuid

from django.conf import settings
from django.db import models


class BrokerConnection(models.Model):
    MODE_READ_ONLY = "read_only"
    MODE_PAPER = "paper_orders"
    MODES = [(MODE_READ_ONLY, "Read only"), (MODE_PAPER, "Paper orders")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="broker_connections")
    ref = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    broker = models.CharField(max_length=20, default="alpaca")
    label = models.CharField(max_length=60)
    mode = models.CharField(max_length=20, choices=MODES, default=MODE_READ_ONLY)
    enabled = models.BooleanField(default=True)
    account = models.JSONField(default=dict, blank=True)
    last_synced = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True, default="")
    drift = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def key_secret_name(self):
        return f"alpaca-{self.ref.hex}-key"

    @property
    def secret_secret_name(self):
        return f"alpaca-{self.ref.hex}-secret"


class BrokerOrder(models.Model):
    TERMINAL = ["filled", "canceled", "expired", "rejected", "replaced", "not_found", "error"]

    connection = models.ForeignKey(BrokerConnection, on_delete=models.CASCADE, related_name="orders")
    client_order_id = models.CharField(max_length=64, unique=True)
    broker_order_id = models.CharField(max_length=64, blank=True, default="")
    symbol = models.CharField(max_length=12)
    side = models.CharField(max_length=4, default="buy")
    qty = models.IntegerField()
    entry_hint = models.FloatField()
    stop_price = models.FloatField()
    target_price = models.FloatField()
    status = models.CharField(max_length=24, default="pending_submit")
    filled_qty = models.FloatField(default=0)
    filled_avg_price = models.FloatField(null=True, blank=True)
    slippage_pct = models.FloatField(null=True, blank=True)
    source = models.CharField(max_length=20, default="ticket")
    paper_position_id = models.IntegerField(null=True, blank=True)
    error = models.CharField(max_length=300, blank=True, default="")
    raw = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]