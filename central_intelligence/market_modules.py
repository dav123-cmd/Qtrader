from dataclasses import asdict, dataclass, field


@dataclass
class MarketView:
    """What a market module reports to the central AI."""
    name: str
    facts: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    blockers: list = field(default_factory=list)       # force NO TRADE
    not_assessed: list = field(default_factory=list)
    config_overrides: dict = field(default_factory=dict)  # only atr_stop_mult and min_rr are honoured

    def to_dict(self):
        return asdict(self)


class MarketModule:
    market = ""

    def assess(self, instrument, now):
        raise NotImplementedError


_registry = {}


def register(module):
    _registry[module.market] = module


def get_module(market):
    return _registry.get(market)