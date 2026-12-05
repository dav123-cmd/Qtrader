from abc import ABC, abstractmethod

from ..constants import DataType


class ProviderError(Exception):
    pass

class SymbolNotSupported(ProviderError):
    """The provider is fine, but it does not list this symbol."""


class BaseProvider(ABC):
    """Every data provider implements this interface. The rest of the app never
    talks to a provider directly, only through MarketDataService."""

    name = "base"
    supported_markets = ()
    data_type = DataType.HISTORICAL  # what kind of feed this provider offers

    def supports(self, market):
        return market in self.supported_markets

    @abstractmethod
    def get_candles(self, symbol, timeframe, limit=500, end=None):
        """Return a list of CandleData using the provider's own symbol."""

    @abstractmethod
    def get_quote(self, symbol):
        """Return a Quote."""