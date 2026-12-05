from dataclasses import dataclass, replace
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from .constants import DataType, Timeframe
from .models import Candle, ProviderHealth
from .providers.base import ProviderError, SymbolNotSupported
from .providers.registry import get_provider
from .validation import ValidationReport, validate_candles

QUOTE_CACHE_SECONDS = 5


@dataclass
class CandleResult:
    symbol: str
    timeframe: str
    candles: list
    data_type: str
    source: str
    report: ValidationReport
    from_cache: bool = False


def record_health(provider_name, ok, error=""):
    obj, _ = ProviderHealth.objects.get_or_create(provider=provider_name)
    now = timezone.now()
    obj.last_checked = now
    if ok:
        obj.is_healthy = True
        obj.last_success = now
        obj.consecutive_failures = 0
        obj.last_error = ""
    else:
        obj.is_healthy = False
        obj.consecutive_failures += 1
        obj.last_error = str(error)[:500]
    obj.save()


class MarketDataService:
    """The only entry point the rest of the app uses to get market data."""

    def _provider_for(self, instrument):
        name = settings.MARKET_DATA["PROVIDERS"].get(instrument.market)
        if not name:
            raise ProviderError(f"No provider configured for market '{instrument.market}'")
        provider = get_provider(name)
        if not provider.supports(instrument.market):
            raise ProviderError(f"Provider '{name}' does not support {instrument.market}")
        return provider

    def get_candles(self, instrument, timeframe, limit=500, use_cache=True):
        tf = Timeframe(timeframe)
        provider = self._provider_for(instrument)
        key = f"md:candles:{provider.name}:{instrument.symbol}:{tf.value}:{limit}"

        if use_cache:
            cached = cache.get(key)
            if cached is not None:
                return replace(cached, from_cache=True)

        try:
            raw = provider.get_candles(instrument.provider_symbol(provider.name), tf, limit=limit)
        except SymbolNotSupported:
            raise
        except Exception as exc:
            record_health(provider.name, False, exc)
            raise ProviderError(f"{provider.name} failed: {exc}") from exc
        record_health(provider.name, True)

        cleaned, report = validate_candles(raw, tf)
        data_type = (DataType.SAMPLE if provider.data_type == DataType.SAMPLE
                     else DataType.HISTORICAL)
        self._store(instrument, tf, cleaned, provider.name, data_type)

        result = CandleResult(
            symbol=instrument.symbol, timeframe=tf.value, candles=cleaned,
            data_type=data_type.value, source=provider.name, report=report,
        )
        ttl = settings.MARKET_DATA["CACHE_SECONDS"].get(tf.value, 60)
        cache.set(key, result, ttl)
        return result

    def get_quote(self, instrument):
        provider = self._provider_for(instrument)
        key = f"md:quote:{provider.name}:{instrument.symbol}"
        cached = cache.get(key)
        if cached is not None:
            return cached
        try:
            quote = provider.get_quote(instrument.provider_symbol(provider.name))
        except SymbolNotSupported:
            raise
        except Exception as exc:
            record_health(provider.name, False, exc)
            raise ProviderError(f"{provider.name} failed: {exc}") from exc
        record_health(provider.name, True)
        cache.set(key, quote, QUOTE_CACHE_SECONDS)
        return quote

    @staticmethod
    def _store(instrument, tf, candles, source, data_type):
        rows = [
            Candle(
                instrument=instrument, timeframe=tf.value, timestamp=c.timestamp,
                open=Decimal(str(c.open)), high=Decimal(str(c.high)),
                low=Decimal(str(c.low)), close=Decimal(str(c.close)),
                volume=Decimal(str(c.volume)), source=source, data_type=data_type.value,
            )
            for c in candles
        ]
        Candle.objects.bulk_create(
            rows, batch_size=1000, update_conflicts=True,
            unique_fields=["instrument", "timeframe", "timestamp", "source"],
            update_fields=["open", "high", "low", "close", "volume", "data_type"],
        )
