from django.db import models

# Create your models here.
from django.conf import settings
from django.db import models


class Decision(models.Model):
    class Action(models.TextChoices):
        BUY = "BUY", "Buy"
        SELL = "SELL", "Sell"
        HOLD = "HOLD", "Hold"
        NO_TRADE = "NO TRADE", "No trade"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="decisions",
    )
    instrument = models.ForeignKey(
        "market_data.Instrument", on_delete=models.CASCADE, related_name="decisions"
    )
    trade_timeframe = models.CharField(max_length=5)
    action = models.CharField(max_length=10, choices=Action.choices)
    evidence_score = models.FloatField(null=True, blank=True)
    entry_price = models.DecimalField(max_digits=20, decimal_places=8, null=True, blank=True)
    stop_loss = models.DecimalField(max_digits=20, decimal_places=8, null=True, blank=True)
    take_profit = models.DecimalField(max_digits=20, decimal_places=8, null=True, blank=True)
    risk_reward = models.FloatField(null=True, blank=True)
    data_type = models.CharField(max_length=12, blank=True)
    payload = models.JSONField()  # the full decision, exactly as it was shown
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["instrument", "-created_at"])]

    def __str__(self):
        return f"{self.action} {self.instrument.symbol} {self.trade_timeframe} ({self.created_at:%Y-%m-%d %H:%M})"