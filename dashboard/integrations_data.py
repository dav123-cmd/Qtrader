import time
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

RECENT = timedelta(hours=6)
BROKER_STALE_MINUTES = 15
PROVIDER_INFO = {
    "kraken": ("Kraken", "Crypto prices (public API, no key needed)"),
    "yahoo": ("Yahoo Finance", "Forex, stocks, commodities and indices (unofficial, often delayed)"),
    "mock": ("Sample data", "Generated test data, not real prices"),
}
PREFERRED_TEST_SYMBOL = {"kraken": "BTCUSD", "yahoo": "EURUSD"}


def _iso(value):
    return value.isoformat() if value else None


def provider_status(name, health, now):
    if name == "mock":
        return "sample", "Generated sample data. These are not real prices."
    if health is None:
        return "untested", "No request has been made yet."
    if not health.is_healthy:
        level = "down" if health.consecutive_failures >= 3 else "degraded"
        return level, f"{health.consecutive_failures} failure(s) in a row. {str(health.last_error)[:200]}".strip()
    if health.last_success is None:
        return "untested", "No successful request yet."
    if now - health.last_success <= RECENT:
        minutes = int((now - health.last_success).total_seconds() // 60)
        return "working", f"Last successful request {minutes} min ago."
    return "idle", "Healthy, but no successful request in the last 6 hours."


def provider_rows(now):
    from market_data.models import ProviderHealth
    from market_data.providers.registry import get_provider

    by_provider = {}
    for market, name in settings.MARKET_DATA.get("PROVIDERS", {}).items():
        by_provider.setdefault(name, []).append(market)
    health = {h.provider: h for h in ProviderHealth.objects.filter(provider__in=list(by_provider))}
    rows = []
    for name in sorted(by_provider):
        label, about = PROVIDER_INFO.get(name, (name.title(), ""))
        record = health.get(name)
        status, detail = provider_status(name, record, now)
        try:
            feed = get_provider(name).data_type.value
        except Exception:
            feed = None
        rows.append({
            "id": f"provider:{name}", "provider": name, "name": label, "about": about,
            "markets": sorted(by_provider[name]), "feed": feed, "status": status, "detail": detail,
            "last_success": _iso(record.last_success if record else None),
            "failures": record.consecutive_failures if record else 0, "can_test": name != "mock",
        })
    return rows


def broker_rows(user, now):
    from trade_execution.models import BrokerConnection

    rows = []
    for conn in BrokerConnection.objects.filter(user=user):
        account = conn.account or {}
        age = (now - conn.last_synced).total_seconds() / 60 if conn.last_synced else None
        if not conn.enabled:
            status, detail = "disabled", "This connection is switched off."
        elif conn.last_error:
            status, detail = "down", conn.last_error
        elif age is None:
            status, detail = "untested", "Not synced yet."
        elif age > BROKER_STALE_MINUTES:
            status, detail = "idle", f"Last sync {round(age)} min ago (the scheduler syncs every 5 minutes)."
        elif account.get("trading_blocked") or account.get("account_blocked"):
            status, detail = "degraded", "The broker reports that trading is blocked for this account."
        else:
            status, detail = "working", f"Synced {max(0, round(age))} min ago."
        rows.append({
            "id": f"broker:{conn.pk}", "name": f"Alpaca paper: {conn.label}",
            "about": "Paper orders enabled" if conn.mode == conn.MODE_PAPER else "Read-only",
            "mode": conn.mode, "account_status": account.get("status"), "equity": account.get("equity"),
            "last_synced": _iso(conn.last_synced), "status": status, "detail": detail, "can_test": True,
        })
    if not rows:
        rows.append({"id": None, "name": "Alpaca paper", "about": "No connection yet", "status": "not_configured",
                     "detail": "Add one on the Trade Execution page.", "can_test": False})
    return rows


def _summary(rows):
    return {"working": sum(1 for r in rows if r["status"] == "working"), "total": len(rows)}


def build_integrations(user, now=None):
    now = now or timezone.now()
    providers, brokers = provider_rows(now), broker_rows(user, now)
    return {"providers": providers, "brokers": brokers,
            "summary": {"providers": _summary(providers), "brokers": _summary(brokers)},
            "other_brokers_note": "Alpaca paper is the only broker adapter built so far.",
            "generated_at": now.isoformat()}


# ---- live tests (real network calls, read-only) ----

def test_provider(name):
    from market_data.models import Instrument
    from market_data.providers.base import ProviderError, SymbolNotSupported
    from market_data.services import MarketDataService

    markets = [m for m, p in settings.MARKET_DATA.get("PROVIDERS", {}).items() if p == name]
    if not markets:
        return {"ok": False, "detail": "No market uses this provider.", "latency_ms": None}
    pool = list(Instrument.objects.filter(market__in=markets, is_active=True))
    if not pool:
        return {"ok": False, "detail": "No active instrument uses this provider. Run seed_instruments.", "latency_ms": None}
    preferred = PREFERRED_TEST_SYMBOL.get(name)
    pool.sort(key=lambda i: (i.symbol != preferred, i.symbol))
    tried = 0
    for instrument in pool[:4]:
        started = time.monotonic()
        try:
            quote = MarketDataService().get_quote(instrument)
        except SymbolNotSupported:
            tried += 1
            continue
        except ProviderError as exc:
            return {"ok": False, "detail": f"{instrument.symbol}: {str(exc)[:250]}",
                    "latency_ms": int((time.monotonic() - started) * 1000)}
        ms = int((time.monotonic() - started) * 1000)
        return {"ok": True, "detail": f"{instrument.symbol} quote {quote.price} ({quote.data_type.value}) in {ms} ms",
                "latency_ms": ms}
    return {"ok": False, "detail": f"None of the {tried} instruments tried is supported by this provider.",
            "latency_ms": None}


def test_broker(user, ident):
    from accounts.crypto import DecryptionError
    from trade_execution import service as exec_service
    from trade_execution.alpaca import BrokerError
    from trade_execution.models import BrokerConnection

    conn = BrokerConnection.objects.filter(pk=int(ident), user=user).first() if ident.isdigit() else None
    if conn is None:
        return {"ok": False, "detail": "Connection not found.", "checks": []}
    checks = []

    def step(name, call, describe):
        started = time.monotonic()
        try:
            value = call()
        except (BrokerError, exec_service.ExecutionError, DecryptionError) as exc:
            checks.append({"name": name, "ok": False, "detail": str(exc)[:200], "ms": None})
            return False, None
        checks.append({"name": name, "ok": True, "detail": describe(value),
                       "ms": int((time.monotonic() - started) * 1000)})
        return True, value

    def sync():
        result = exec_service.sync_connection(conn)
        if not result["ok"]:
            raise exec_service.ExecutionError(result["error"])
        return result

    ok, client = step("Stored credentials", lambda: exec_service.client_for(conn), lambda _: "Found in the encrypted vault")
    if ok:
        ok, _ = step("Account", lambda: exec_service.summarize_account(client.account()),
                     lambda a: f"{a['status']}, equity {a['equity']}, buying power {a['buying_power']}")
    if ok:
        ok, _ = step("Positions", client.positions, lambda p: f"{len(p)} open")
    if ok:
        ok, _ = step("Orders", lambda: client.orders(limit=5), lambda o: f"{len(o)} recent")
    if ok:
        ok, _ = step("Reconcile", sync,
                     lambda r: f"{r['orders_updated']} order(s) updated, {len(r['drift'])} unexpected position(s)")
    passed = all(c["ok"] for c in checks)
    failing = next((c for c in checks if not c["ok"]), None)
    return {"ok": passed, "detail": "All checks passed." if passed else f"{failing['name']} failed: {failing['detail']}",
            "checks": checks}


def run_test(user, target):
    kind, _, ident = str(target).partition(":")
    if kind == "provider" and ident:
        return test_provider(ident)
    if kind == "broker" and ident:
        return test_broker(user, ident)
    raise ValueError("Unknown test target.")