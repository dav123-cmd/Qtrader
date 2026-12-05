from .base import ProviderError
from .kraken import KrakenProvider
from .mock import MockProvider
from .yahoo import YahooProvider

_providers = {}


def register(provider):
    _providers[provider.name] = provider


def get_provider(name):
    try:
        return _providers[name]
    except KeyError:
        raise ProviderError(f"Unknown data provider: {name}")


def all_providers():
    return list(_providers.values())


register(MockProvider())
register(KrakenProvider())
register(YahooProvider())