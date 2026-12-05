from datetime import time

from central_intelligence.market_modules import MarketModule, MarketView, register
from market_data import sessions

US_INDICES = {"NAS100", "SPX500", "US30"}
CASH_SESSIONS = {  # symbol -> (timezone, open, close), local exchange time
    "UK100": (sessions.LONDON, time(8, 0), time(16, 30)),
    "GER40": (sessions.BERLIN, time(9, 0), time(17, 30)),
}


class IndicesIntelligence(MarketModule):
    market = "indices"

    def assess(self, instrument, now):
        view = MarketView("indices")
        symbol = instrument.symbol

        if symbol in US_INDICES:
            status = sessions.us_equity_status(now)
            view.facts = {"exchange": "US regular session", "state": status["state"],
                          "exchange_time": status["local_time"]}
            if status["early_close"]:
                view.notes.append("Early close today (13:00 New York).")
            if status["state"] == "open" and (status["minutes_since_open"] or 99) < 15:
                view.warnings.append("The first 15 minutes after the open are often volatile.")
        elif symbol in CASH_SESSIONS:
            tz, opens, closes = CASH_SESSIONS[symbol]
            status = sessions.weekday_session_status(now, tz, opens, closes)
            view.facts = {"exchange": "cash session", "state": status["state"],
                          "exchange_time": status["local_time"]}
            view.notes.append("Holiday calendars for this exchange are not modelled; a closed exchange "
                              "on a holiday is only caught by the stale-data check.")
        else:
            return view.to_dict()

        if status["state"] != "open":
            view.blockers.append(f"The {symbol} cash session is not open ({status['reason']}).")

        view.not_assessed.append("economic releases and index-specific events (not integrated yet)")
        return view.to_dict()


register(IndicesIntelligence())