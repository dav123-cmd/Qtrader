from django.db import models

# Create your models here.
from django.db import models

from .constants import MARKET_CHOICES, TIMEFRAME_CHOICES


class Instrument(models.Model):
    symbol = models.CharField(max_length=20, unique=True)  # our canonical symbol
    name = models.CharField(max_length=80)
    market = models.CharField(max_length=20, choices=MARKET_CHOICES)
    # e.g. {"binance": "BTCUSDT", "yahoo": "BTC-USD"}
    provider_symbols = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["market", "symbol"]

    def provider_symbol(self, provider_name):
        return self.provider_symbols.get(provider_name, self.symbol)

    def __str__(self):
        return self.symbol


class Candle(models.Model):
    instrument = models.ForeignKey(Instrument, on_delete=models.CASCADE, related_name="candles")
    timeframe = models.CharField(max_length=5, choices=TIMEFRAME_CHOICES)
    timestamp = models.DateTimeField()  # candle open time, UTC
    open = models.DecimalField(max_digits=20, decimal_places=8)
    high = models.DecimalField(max_digits=20, decimal_places=8)
    low = models.DecimalField(max_digits=20, decimal_places=8)
    close = models.DecimalField(max_digits=20, decimal_places=8)
    volume = models.DecimalField(max_digits=24, decimal_places=8, default=0)
    source = models.CharField(max_length=30)
    data_type = models.CharField(max_length=12)

    class Meta:
        ordering = ["timestamp"]
        constraints = [
            models.UniqueConstraint(
                fields=["instrument", "timeframe", "timestamp", "source"],
                name="uniq_candle",
            )
        ]
        indexes = [models.Index(fields=["instrument", "timeframe", "-timestamp"])]

    def __str__(self):
        return f"{self.instrument.symbol} {self.timeframe} {self.timestamp:%Y-%m-%d %H:%M}"


class ProviderHealth(models.Model):
    provider = models.CharField(max_length=30, unique=True)
    is_healthy = models.BooleanField(default=True)
    last_checked = models.DateTimeField(null=True, blank=True)
    last_success = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    consecutive_failures = models.PositiveIntegerField(default=0)

    def __str__(self):
        return f"{self.provider} ({'healthy' if self.is_healthy else 'unhealthy'})"