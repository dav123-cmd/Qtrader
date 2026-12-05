from central_intelligence.market_modules import MarketModule, MarketView, register

MAJORS = {"BTCUSD", "ETHUSD"}


class CryptoIntelligence(MarketModule):
    market = "crypto"

    def assess(self, instrument, now):
        view = MarketView("crypto")
        weekend = now.weekday() >= 5  # now is UTC
        major = instrument.symbol in MAJORS

        view.facts = {"trades_24_7": True, "tier": "major" if major else "altcoin", "weekend": weekend}

        if weekend:
            view.warnings.append("Weekend: crypto liquidity is typically thinner and moves can be sharper.")
        if not major:
            view.notes.append("Altcoins are usually more volatile than BTC and ETH, so a wider stop is used.")
            view.config_overrides["atr_stop_mult"] = 2.0

        view.not_assessed.append(
            "exchange outages, funding rates, and regulatory or on-chain news (not integrated yet)")
        return view.to_dict()


register(CryptoIntelligence())