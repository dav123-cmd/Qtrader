from central_intelligence.market_modules import MarketModule, MarketView, register
from market_data import sessions

# Instruments given a wider stop. Edit freely; this is a judgement call, not a rule of nature.
WIDE_STOP = {"TSLA", "NVDA"}


class StocksIntelligence(MarketModule):
    market = "stocks"

    def assess(self, instrument, now):
        view = MarketView("stocks")
        status = sessions.us_equity_status(now)

        view.facts = {
            "exchange": "US regular session",
            "state": status["state"],
            "exchange_time": status["local_time"],
            "early_close": status["early_close"],
        }

        if status["state"] != "open":
            view.blockers.append(f"The US stock market is not in its regular session ({status['reason']}).")
        else:
            if status["minutes_since_open"] is not None and status["minutes_since_open"] < 15:
                view.warnings.append("The first 15 minutes after the open are often volatile.")
            if status["early_close"]:
                view.notes.append("Early close today (13:00 New York).")

        if instrument.symbol in WIDE_STOP:
            view.notes.append("This stock is configured as high-volatility, so a wider stop is used.")
            view.config_overrides["atr_stop_mult"] = 2.0

        view.not_assessed += [
            "earnings dates and corporate actions (not integrated yet)",
            "pre-market and after-hours trading (not modelled)",
        ]
        return view.to_dict()


register(StocksIntelligence())