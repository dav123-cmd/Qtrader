# Single source of truth for the sidebar and the section pages.
# Each entry: slug, title, Font Awesome icon, group, phase that builds it.

NAV_ITEMS = [
    # Core
    {"slug": "overview", "title": "Overview", "icon": "fa-gauge-high", "group": "Core", "phase": 2},
    {"slug": "ai-chatbot", "title": "AI Chatbot", "icon": "fa-comments", "group": "Core", "phase": 6},
    {"slug": "central-intelligence", "title": "Central AI Intelligence", "icon": "fa-brain", "group": "Core", "phase": 5},
    {"slug": "market-scanner", "title": "Market Scanner", "icon": "fa-magnifying-glass-chart", "group": "Core", "phase": 9},
    # Markets
    {"slug": "forex", "title": "Forex", "icon": "fa-money-bill-transfer", "group": "Markets", "phase": 3},
    {"slug": "crypto", "title": "Cryptocurrency", "icon": "fa-bitcoin-sign", "group": "Markets", "phase": 3},
    {"slug": "stocks", "title": "Stocks", "icon": "fa-chart-line", "group": "Markets", "phase": 3},
    {"slug": "commodities", "title": "Commodities", "icon": "fa-oil-can", "group": "Markets", "phase": 3},
    {"slug": "indices", "title": "Indices", "icon": "fa-chart-column", "group": "Markets", "phase": 3},
    # Trading
    {"slug": "signals", "title": "Trading Signals", "icon": "fa-signal", "group": "Trading", "phase": 9},
    {"slug": "bots", "title": "Trading Bots", "icon": "fa-robot", "group": "Trading", "phase": 15},
    {"slug": "execution", "title": "Trade Execution", "icon": "fa-link", "group": "Trading", "phase": 15},
    {"slug": "positions", "title": "Active Positions", "icon": "fa-layer-group", "group": "Trading", "phase": 12},
    {"slug": "journal", "title": "Trading Journal", "icon": "fa-book", "group": "Trading", "phase": 12},
    # Analytics
    {"slug": "backtesting", "title": "Backtesting", "icon": "fa-flask", "group": "Analytics", "phase": 13},
    {"slug": "ai-performance", "title": "AI Performance", "icon": "fa-chart-pie", "group": "Analytics", "phase": 8},
    {"slug": "risk", "title": "Risk Management", "icon": "fa-shield-halved", "group": "Analytics", "phase": 11},
    # System
    {"slug": "settings", "title": "Settings", "icon": "fa-gear", "group": "System", "phase": 16},
 {"slug": "integrations", "title": "Integrations", "icon": "fa-plug", "group": "System", "phase": 16},
]

SECTIONS = {item["slug"]: item for item in NAV_ITEMS}


def grouped_nav():
    groups = {}
    for item in NAV_ITEMS:
        groups.setdefault(item["group"], []).append(item)
    return list(groups.items())