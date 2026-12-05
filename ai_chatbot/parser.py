import re
from dataclasses import dataclass, field
from typing import Optional
from ai_memory.language import parse_time_window, topic_words
MANUAL_ALIASES = {
    "bitcoin": "BTCUSD", "btc": "BTCUSD", "ethereum": "ETHUSD", "ether": "ETHUSD", "eth": "ETHUSD",
    "solana": "SOLUSD", "sol": "SOLUSD", "bnb": "BNBUSD", "binance coin": "BNBUSD",
    "ripple": "XRPUSD", "xrp": "XRPUSD",
    "gold": "XAUUSD", "xau": "XAUUSD", "silver": "XAGUSD", "xag": "XAGUSD",
    "oil": "WTIUSD", "crude": "WTIUSD", "crude oil": "WTIUSD", "wti": "WTIUSD",
    "natural gas": "NATGAS", "nat gas": "NATGAS", "natgas": "NATGAS",
    "nasdaq": "NAS100", "nasdaq 100": "NAS100", "nas100": "NAS100",
    "s&p 500": "SPX500", "s&p": "SPX500", "sp500": "SPX500", "spx": "SPX500", "spx500": "SPX500",
    "dow": "US30", "dow jones": "US30", "us30": "US30",
    "ftse": "UK100", "ftse 100": "UK100", "uk100": "UK100",
    "dax": "GER40", "ger40": "GER40",
    "apple": "AAPL", "microsoft": "MSFT", "nvidia": "NVDA", "tesla": "TSLA", "amazon": "AMZN",
}


def _tf(body):
    return r"(?<![a-z0-9])(?:" + body + r")(?![a-z0-9])"


SUPPORTED_TIMEFRAMES = [
    ("4h", _tf(r"4\s*-?\s*h(?:ours?|r)?|four\s+hour|h4")),
    ("15m", _tf(r"15\s*-?\s*m(?:in(?:ute)?s?)?|m15")),
    ("1h", _tf(r"1\s*-?\s*h(?:ours?|r)?|one\s+hour|hourly|h1")),
]
UNSUPPORTED_TIMEFRAMES = [
    ("daily", _tf(r"daily|1\s*-?\s*d")),
    ("weekly", _tf(r"weekly|1\s*-?\s*w")),
    ("5m", _tf(r"5\s*-?\s*m(?:in(?:ute)?s?)?")),
    ("30m", _tf(r"30\s*-?\s*m(?:in(?:ute)?s?)?")),
    ("1m", _tf(r"1\s*-?\s*m(?:in(?:ute)?s?)?")),
]
MARKET_WORDS = {
    "forex": r"\bforex\b|\bfx\b|currenc",
    "crypto": r"crypto",
    "stocks": r"\bstocks?\b|\bequit|\bshares\b",
    "commodities": r"commodit",
    "indices": r"\bindices\b|\bindexes\b|\bindex\b",
}

REMEMBER = re.compile(
    r"^\s*(?:please\s+)?(?:remember\b(?:\s+that\b)?|note\b(?:\s+that\b)?|save\s+(?:a\s+)?note\b)\s*[:,\-]?\s*(.+)$",
    re.IGNORECASE | re.DOTALL)
FORGET = re.compile(r"^\s*(?:please\s+)?(?:forget|delete|remove)\s+note\s*#?\s*(\d+)\s*$", re.IGNORECASE)



@dataclass
class Parsed:
    text: str
    intent: str = "unknown"
    instruments: list = field(default_factory=list)
    timeframe: Optional[str] = None
    unsupported_timeframe: Optional[str] = None
    market: Optional[str] = None
    numbers: dict = field(default_factory=dict)



    note_text: Optional[str] = None
    note_id: Optional[int] = None
    window: Optional[dict] = None
    continue_requested: bool = False
    topic_words: list = field(default_factory=list)

def _aliases(catalog):
    valid = {symbol for symbol, _, _ in catalog}
    aliases = {a: s for a, s in MANUAL_ALIASES.items() if s in valid}
    for symbol, name, market in catalog:
        aliases[symbol.lower()] = symbol
        aliases[name.lower()] = symbol
        if market == "forex" and len(symbol) == 6:
            aliases[f"{symbol[:3].lower()} {symbol[3:].lower()}"] = symbol
    return aliases


def find_instruments(norm, catalog):
    found = []
    for alias, symbol in _aliases(catalog).items():
        pattern = r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])"
        found.extend((m.start(), symbol) for m in re.finditer(pattern, norm))
    result = []
    for _, symbol in sorted(found):
        if symbol not in result:
            result.append(symbol)
    return result


def find_timeframe(norm):
    for name, pattern in SUPPORTED_TIMEFRAMES:
        if re.search(pattern, norm):
            return name, None
    for name, pattern in UNSUPPORTED_TIMEFRAMES:
        if re.search(pattern, norm):
            return None, name
    return None, None


def find_market(norm):
    for market, pattern in MARKET_WORDS.items():
        if re.search(pattern, norm):
            return market
    return None


def find_numbers(norm):
    def grab(pattern):
        match = re.search(pattern, norm)
        return float(match.group(1).replace(",", "")) if match else None

    found = {
        "balance": grab(r"\b(?:balance|account|equity|capital)\D{0,10}(\d[\d,]*\.?\d*)"),
        "risk_pct": grab(r"\brisk\D{0,10}(\d+\.?\d*)"),
        "entry": grab(r"\bentry\D{0,10}(\d+\.?\d*)"),
        "stop": grab(r"\b(?:stop(?:[- ]?loss)?|sl)\b\D{0,10}(\d+\.?\d*)"),
    }
    return {k: v for k, v in found.items() if v is not None}


def _has(norm, *patterns):
    return any(re.search(p, norm) for p in patterns)


def detect_intent(norm, instruments):
    if _has(norm, r"^(hi|hello|hey)\b", r"\bhelp\b", r"what can you do", r"\bcommands\b"):
        return "help"
    if _has(norm, r"position size", r"lot size", r"how many (lots|units|shares)"):
        return "position_size"
    
    if re.fullmatch(r"(please )?(emergency stop|stop (all )?trading( now)?|activate (the )?(emergency stop|kill switch)|kill switch( on)?)[.! ]*",
                    norm.strip()):
        return "emergency_stop"
    if _has(norm, r"\brisk (status|limits?|budget)\b", r"\bmy (drawdown|exposure)\b"):
        return "risk_status"

    
    if instruments and _has(norm, r"what do you (remember|know) about"):
        return "memory_recall"
    if _has(norm, r"what do you (remember|know)", r"\bmy notes\b",
            r"show (me )?(my )?(notes|preferences|memory)", r"\bmy preferences\b"):
        return "memory_show"
    if _has(norm, r"last week", r"we discussed", r"we talked", r"did we (discuss|talk)", r"continue with",
            r"pick up where", r"(previous|earlier) conversations?", r"search my (chats|conversations)"):
        return "memory_recall"

    if _has(norm, r"\bsentiment\b"):
        return "sentiment"

    if instruments and _has(norm, r"\bstrateg", r"\bregime\b"):
        return "strategy_fit"
    if _has(norm, r"(which|best|top) strateg", r"strateg(y|ies) (performance|results|ranking|performed)"):
        return "strategy_report"
    if _has(norm, r"\bpaper trade (this|it|that)\b", r"\bopen a paper (trade|position)\b"):
        return "paper_trade"
    if _has(norm, r"\b(open|paper|my) positions\b", r"\bpending (approvals|proposals)\b"):
        return "positions"
    if _has(norm, r"\bjournal\b", r"\bwin rate\b", r"\bmy (paper )?(performance|results)\b", r"\bhow am i doing\b"):
        return "journal_summary"
    if _has(norm, r"mistakes", r"performed best", r"\breview my\b", r"win rate",
            r"my performance", r"\bjournal\b", r"which strategy"):
        return "review"
    if _has(norm, r"(previous|past|recent) (trading )?decisions", r"decision history",
            r"my (recent|previous|past) trades"):
        return "recent_decisions"
    if "compare" in norm and len(instruments) >= 2:
        return "compare"
    if _has(norm, r"\bscan\b", r"opportunit", r"strongest", r"best (trading )?(setup|trade)", r"top setups?") \
            or (not instruments and _has(norm, r"breakouts?")):
        return "scan"
    if _has(norm, r"multiple timeframes", r"multi.?timeframe", r"all timeframes", r"timeframe alignment"):
        return "mtf"
    if _has(norm, r"\bwhy\b", r"\bexplain\b", r"reasoning"):
        return "explain"
    if instruments or _has(norm, r"\banaly[sz]"):
        return "analyse"
    return "unknown"


def parse(text, catalog, now=None):
    lower = text.strip().lower()
    # "eur/usd" -> "eurusd": drop slashes between letters only
    norm = re.sub(r"(?<=[a-z])\s*/\s*(?=[a-z])", "", lower)
    timeframe, unsupported = find_timeframe(norm)
    parsed = Parsed(
        text=text,
        instruments=find_instruments(norm, catalog),
        timeframe=timeframe,
        unsupported_timeframe=unsupported,
        market=find_market(norm),
        numbers=find_numbers(norm),
    )

    forget = FORGET.match(text)
    if forget:
        parsed.intent, parsed.note_id = "forget", int(forget.group(1))
        return parsed
    remember = REMEMBER.match(text)
    if remember:
        parsed.intent, parsed.note_text = "remember", remember.group(1).strip()
        return parsed

    parsed.intent = detect_intent(norm, parsed.instruments)
    if parsed.intent == "memory_recall":
        parsed.window = parse_time_window(norm, now)
        parsed.continue_requested = bool(re.search(r"\bcontinue\b|pick up where", norm))
        parsed.topic_words = topic_words(norm)
    return parsed