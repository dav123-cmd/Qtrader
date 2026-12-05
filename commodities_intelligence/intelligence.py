from central_intelligence.market_modules import MarketModule, MarketView, register
from market_data import sessions

PRECIOUS = {"XAUUSD", "XAGUSD"}
ENERGY = {"WTIUSD", "NATGAS"}


class CommoditiesIntelligence(MarketModule):
    market = "commodities"

    def assess(self, instrument, now):
        view = MarketView("commodities")
        symbol = instrument.symbol
        status = sessions.cme_globex_status(now)

        view.facts = {
            "group": "precious metals" if symbol in PRECIOUS else "energy" if symbol in ENERGY else "other",
            "futures_session_open": status["open"],
        }
        view.notes.append("Prices come from front-month futures, not spot, and can jump when contracts roll over.")

        if not status["open"]:
            view.blockers.append(f"The futures market is closed ({status['reason']}).")
        else:
            if symbol == "WTIUSD" and sessions.eia_report_window(now, "crude"):
                view.warnings.append("The weekly EIA crude inventory report is due around now (Wednesday 10:30 New York).")
            if symbol == "NATGAS" and sessions.eia_report_window(now, "natgas"):
                view.warnings.append("The weekly EIA natural gas storage report is due around now (Thursday 10:30 New York).")

        if symbol == "NATGAS":
            view.notes.append("Natural gas is very volatile, so a wider stop is used.")
            view.config_overrides["atr_stop_mult"] = 2.0

        view.not_assessed += [
            "contract roll dates and CME holiday schedules (not modelled)",
            "OPEC, geopolitical and macro news (not integrated yet)",
        ]
        return view.to_dict()


register(CommoditiesIntelligence())