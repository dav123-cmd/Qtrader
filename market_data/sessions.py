import calendar
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from dateutil.easter import easter

NY = ZoneInfo("America/New_York")
LONDON = ZoneInfo("Europe/London")
BERLIN = ZoneInfo("Europe/Berlin")
TOKYO = ZoneInfo("Asia/Tokyo")
SYDNEY = ZoneInfo("Australia/Sydney")


# ---------- calendar helpers ----------

def nth_weekday(year, month, weekday, n):
    """The n-th given weekday of a month (Monday=0). n=1 is the first."""
    first = datetime(year, month, 1).date()
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def last_weekday(year, month, weekday):
    last = datetime(year, month, calendar.monthrange(year, month)[1]).date()
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def nyse_holidays(year):
    """Main NYSE full-day closures. Returns {date: name}. Early closes are handled separately."""
    holidays = {}

    def add(day, name, saturday_observed=True):
        if day.weekday() == 5:      # Saturday -> observed on Friday
            if saturday_observed:
                holidays[day - timedelta(days=1)] = f"{name} (observed)"
        elif day.weekday() == 6:    # Sunday -> observed on Monday
            holidays[day + timedelta(days=1)] = f"{name} (observed)"
        else:
            holidays[day] = name

    add(datetime(year, 1, 1).date(), "New Year's Day", saturday_observed=False)
    holidays[nth_weekday(year, 1, 0, 3)] = "Martin Luther King Jr. Day"
    holidays[nth_weekday(year, 2, 0, 3)] = "Presidents' Day"
    holidays[easter(year) - timedelta(days=2)] = "Good Friday"
    holidays[last_weekday(year, 5, 0)] = "Memorial Day"
    if year >= 2022:
        add(datetime(year, 6, 19).date(), "Juneteenth")
    add(datetime(year, 7, 4).date(), "Independence Day")
    holidays[nth_weekday(year, 9, 0, 1)] = "Labor Day"
    holidays[nth_weekday(year, 11, 3, 4)] = "Thanksgiving Day"
    add(datetime(year, 12, 25).date(), "Christmas Day")
    return holidays


def _is_early_close(day, holidays):
    if day == nth_weekday(day.year, 11, 3, 4) + timedelta(days=1):  # day after Thanksgiving
        return True
    return day.month == 12 and day.day == 24 and day.weekday() < 5 and day not in holidays


# ---------- US equities ----------

def us_equity_status(now):
    local = now.astimezone(NY)
    day = local.date()
    holidays = nyse_holidays(day.year)
    base = {"local_time": local.isoformat(), "early_close": False, "minutes_since_open": None}

    if day.weekday() >= 5:
        return {**base, "state": "closed", "reason": "weekend"}
    if day in holidays:
        return {**base, "state": "closed", "reason": holidays[day]}

    early = _is_early_close(day, holidays)
    close = time(13, 0) if early else time(16, 0)
    t = local.time()
    if time(9, 30) <= t < close:
        opened = datetime.combine(day, time(9, 30), tzinfo=NY)
        minutes = int((local - opened).total_seconds() // 60)
        return {**base, "state": "open", "reason": None,
                "early_close": early, "minutes_since_open": minutes}
    if time(4, 0) <= t < time(9, 30):
        state, reason = "pre_market", "before the regular session opens (09:30 New York)"
    elif close <= t < time(20, 0):
        state, reason = "after_hours", "after the regular session closed" + (" (early close day)" if early else "")
    else:
        state, reason = "closed", "overnight, outside trading hours"
    return {**base, "state": state, "reason": reason, "early_close": early}


def weekday_session_status(now, tz, open_time, close_time):
    """Simple weekday cash session in the exchange's local time. Holidays are not modelled."""
    local = now.astimezone(tz)
    base = {"local_time": local.isoformat()}
    if local.weekday() >= 5:
        return {**base, "state": "closed", "reason": "weekend"}
    if open_time <= local.time() < close_time:
        return {**base, "state": "open", "reason": None}
    return {**base, "state": "closed", "reason": "outside the cash session hours"}


# ---------- forex ----------

FOREX_SESSIONS = {
    "sydney": (SYDNEY, time(8), time(17)),
    "tokyo": (TOKYO, time(9), time(18)),
    "london": (LONDON, time(8), time(17)),
    "new_york": (NY, time(8), time(17)),
}


def forex_status(now):
    local = now.astimezone(NY)
    weekday, t = local.weekday(), local.time()
    if weekday == 5 or (weekday == 4 and t >= time(17)) or (weekday == 6 and t < time(17)):
        return {"open": False,
                "reason": "weekend closure, Friday 17:00 to Sunday 17:00 New York time"}
    return {"open": True, "reason": None}


def forex_sessions(now):
    active = []
    for name, (tz, start, end) in FOREX_SESSIONS.items():
        local = now.astimezone(tz)
        if local.weekday() < 5 and start <= local.time() < end:
            active.append(name)
    return active


def in_rollover_window(now, minutes=15):
    local = now.astimezone(NY)
    rollover = datetime.combine(local.date(), time(17, 0), tzinfo=NY)
    return abs((local - rollover).total_seconds()) <= minutes * 60


# ---------- scheduled-event heuristics ----------

def us_jobs_report_window(now, minutes=60):
    """Heuristic: the US employment report is usually the first Friday of the month, 08:30 New York."""
    local = now.astimezone(NY)
    first_friday = nth_weekday(local.year, local.month, 4, 1)
    release = datetime.combine(first_friday, time(8, 30), tzinfo=NY)
    return abs((local - release).total_seconds()) <= minutes * 60


def eia_report_window(now, report, minutes=30):
    """EIA weekly reports, 10:30 New York: crude inventories on Wednesday, natural gas storage on Thursday."""
    weekday = {"crude": 2, "natgas": 3}[report]
    local = now.astimezone(NY)
    if local.weekday() != weekday:
        return False
    release = datetime.combine(local.date(), time(10, 30), tzinfo=NY)
    return abs((local - release).total_seconds()) <= minutes * 60


# ---------- commodity futures (CME Globex) ----------

def cme_globex_status(now):
    local = now.astimezone(NY)
    weekday, t = local.weekday(), local.time()
    if weekday == 5 or (weekday == 4 and t >= time(17)) or (weekday == 6 and t < time(18)):
        return {"open": False, "reason": "weekly closure, Friday 17:00 to Sunday 18:00 New York time"}
    if weekday < 4 and time(17) <= t < time(18):
        return {"open": False, "reason": "daily maintenance break, 17:00 to 18:00 New York time"}
    return {"open": True, "reason": None}