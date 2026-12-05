import re
from datetime import datetime, timedelta, timezone

NOISE = {
    "what", "this", "that", "with", "about", "last", "week", "month", "yesterday", "today",
    "discuss", "discussed", "talk", "talked", "continue", "pick", "where", "left", "from",
    "have", "does", "your", "conversation", "conversations", "previous", "earlier", "search",
    "chats", "days", "past", "please", "tell", "show", "remember", "know",
}


def topic_words(norm, limit=5):
    """Content words worth searching for in earlier messages."""
    words = []
    for word in re.findall(r"[a-z]{4,}", norm):
        if word not in NOISE and word not in words:
            words.append(word)
    return words[:limit]


def _midnight(moment):
    return moment.replace(hour=0, minute=0, second=0, microsecond=0)


def parse_time_window(norm, now=None):
    """Turn phrases like 'last week' into {'start', 'end', 'label'} in UTC, or None."""
    now = now or datetime.now(timezone.utc)
    today = _midnight(now)
    this_monday = today - timedelta(days=today.weekday())
    day = timedelta(days=1)

    if re.search(r"\blast week\b", norm):
        start, end = this_monday - timedelta(days=7), this_monday
        label = f"last week ({start:%a %d %b} to {(end - day):%a %d %b}, UTC)"
    elif re.search(r"\byesterday\b", norm):
        start, end, label = today - day, today, f"yesterday ({(today - day):%a %d %b}, UTC)"
    elif re.search(r"\btoday\b", norm):
        start, end, label = today, today + day, f"today ({today:%a %d %b}, UTC)"
    elif re.search(r"\bthis week\b", norm):
        start, end, label = this_monday, today + day, f"this week (from {this_monday:%a %d %b}, UTC)"
    elif re.search(r"\blast month\b", norm):
        first_of_this = today.replace(day=1)
        start = (first_of_this - day).replace(day=1)
        end, label = first_of_this, f"last month ({start:%B %Y})"
    else:
        match = re.search(r"\b(?:last|past)\s+(\d+)\s+days?\b", norm)
        if not match:
            return None
        days = min(int(match.group(1)), 365)
        start, end, label = now - timedelta(days=days), now + timedelta(seconds=1), f"the last {days} days"

    return {"start": start, "end": end, "label": label}