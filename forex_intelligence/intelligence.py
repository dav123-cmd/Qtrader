from central_intelligence.market_modules import MarketModule, MarketView, register
from market_data import sessions

# Sessions in which each pair is usually most active (approximate)
HOME_SESSIONS = {
    "EURUSD": {"london", "new_york"},
    "GBPUSD": {"london", "new_york"},
    "USDJPY": {"tokyo", "london", "new_york"},
    "USDCHF": {"london", "new_york"},
    "AUDUSD": {"sydney", "tokyo", "new_york"},
    "USDCAD": {"new_york"},
    "GBPJPY": {"tokyo", "london"},
}


class ForexIntelligence(MarketModule):
    market = "forex"

    def assess(self, instrument, now):
        view = MarketView("forex")
        symbol = instrument.symbol
        status = sessions.forex_status(now)
        active = sessions.forex_sessions(now)
        overlap = "london" in active and "new_york" in active

        view.facts = {
            "market_open": status["open"],
            "active_sessions": active,
            "london_new_york_overlap": overlap,
            "currencies": [symbol[:3], symbol[3:6]] if len(symbol) == 6 else [],
        }

        if not status["open"]:
            view.blockers.append(f"The forex market is closed ({status['reason']}).")
        else:
            home = HOME_SESSIONS.get(symbol, {"london", "new_york"})
            if not set(active) & home:
                view.warnings.append(
                    "Outside the main sessions for this pair: liquidity is usually thinner and spreads wider.")
            if sessions.in_rollover_window(now):
                view.warnings.append("Close to the 17:00 New York daily rollover: spreads are often wide.")
            if "USD" in symbol and sessions.us_jobs_report_window(now):
                view.warnings.append(
                    "The US employment report is often released at this time on the first Friday "
                    "of the month (08:30 New York). Check the actual calendar.")
            if overlap:
                view.notes.append("The London and New York sessions overlap: usually the most liquid period.")

        view.not_assessed.append("central bank decisions and the economic calendar (not integrated yet)")
        return view.to_dict()


register(ForexIntelligence())