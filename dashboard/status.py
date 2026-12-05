import shutil
import time
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.db import connection

HEARTBEAT_MAX_AGE = 180
BACKUP_MAX_AGE_HOURS = 36
MIN_FREE_GB = 2.0


def check_database():
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
        return True
    except Exception:
        return False


def check_cache():
    try:
        cache.set("health_probe", "1", 10)
        return cache.get("health_probe") == "1"
    except Exception:
        return False


def heartbeat_age():
    ts = cache.get("worker_heartbeat")
    return None if ts is None else max(0.0, time.time() - float(ts))


def newest_backup():
    folder = Path(settings.BACKUP_DIR)
    if not folder.is_dir():
        return None, "not_configured"
    files = sorted(folder.glob("qtx-*.dump"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return None, "empty"
    age_hours = (time.time() - files[0].stat().st_mtime) / 3600
    return {"file": files[0].name, "age_hours": round(age_hours, 1), "count": len(files)}, "ok"


def disk_free_gb(path):
    return shutil.disk_usage(path).free / 1e9


def _item(item_id, label, level, detail):
    return {"id": item_id, "label": label, "level": level, "detail": detail}


def system_status():
    items = []
    db, ca = check_database(), check_cache()
    items.append(_item("database", "Database", "ok" if db else "fail", "Reachable" if db else "Not reachable"))
    items.append(_item("cache", "Cache (Redis)", "ok" if ca else "fail", "Reachable" if ca else "Not reachable"))

    age = heartbeat_age()
    if age is None:
        items.append(_item("worker", "Worker and scheduler", "warn", "No heartbeat yet. Are the worker and beat running?"))
    elif age > HEARTBEAT_MAX_AGE:
        items.append(_item("worker", "Worker and scheduler", "warn", f"Last heartbeat {int(age)} seconds ago"))
    else:
        items.append(_item("worker", "Worker and scheduler", "ok", f"Heartbeat {int(age)} seconds ago"))

    info, state = newest_backup()
    if state == "not_configured":
        items.append(_item("backups", "Database backups", "warn", "Backup folder not found"))
    elif state == "empty":
        items.append(_item("backups", "Database backups", "warn", "No backups yet"))
    elif info["age_hours"] > BACKUP_MAX_AGE_HOURS:
        items.append(_item("backups", "Database backups", "warn",
                           f"Newest backup is {info['age_hours']} hours old"))
    else:
        items.append(_item("backups", "Database backups", "ok",
                           f"Newest {info['age_hours']} hours old, {info['count']} kept"))

    data_dir = Path(settings.BASE_DIR) / "data"
    free = disk_free_gb(data_dir if data_dir.exists() else settings.BASE_DIR)
    items.append(_item("disk", "Disk space", "ok" if free >= MIN_FREE_GB else "warn", f"{free:.1f} GB free"))

    levels = {i["level"] for i in items}
    overall = "fail" if "fail" in levels else "warn" if "warn" in levels else "ok"
    flags = {
        "debug": settings.DEBUG,
        "secure_cookies": bool(settings.SESSION_COOKIE_SECURE),
        "require_2fa": settings.SECURITY["REQUIRE_2FA"],
        "encryption_key": bool(settings.FIELD_ENCRYPTION_KEYS),
        "broker_orders_enabled": settings.BROKERS["ORDERS_ENABLED"],
        "behind_proxy": settings.SECURITY.get("TRUST_PROXY_HEADERS", False),
    }
    return {"overall": overall, "checks": items, "flags": flags}