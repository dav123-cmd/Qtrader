from django.conf import settings
from django.core import checks as django_checks
from django.core.checks import run_checks
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from config.prodcheck import production_problems

from . import status


SOFT_ERRORS = {"mail.E001"}





from django.db import connection
from django.db.utils import OperationalError, ProgrammingError

def _users_table_ready():
    try:
        return "accounts_user" in connection.introspection.table_names()
    except (OperationalError, ProgrammingError):
        return False















def collect():
    from django.contrib.auth import get_user_model
    from accounts.models import TwoFactorProfile

    rows = []

    def add(level, label, detail=""):
        rows.append((level, label, detail))

    problems = production_problems(settings.SECRET_KEY, settings.ALLOWED_HOSTS, settings.FIELD_ENCRYPTION_KEYS)
    for problem in problems:
        add("FAIL", "Configuration", problem)
    if not problems:
        add("PASS", "Configuration", "Secret key, hosts and encryption key look sound")

    add("PASS" if status.check_database() else "FAIL", "Database")
    add("PASS" if status.check_cache() else "FAIL", "Cache (Redis)")

    try:
        executor = MigrationExecutor(connection)
        pending = executor.migration_plan(executor.loader.graph.leaf_nodes())
        add("FAIL" if pending else "PASS", "Migrations", f"{len(pending)} pending" if pending else "All applied")
    except Exception as exc:
        add("FAIL", "Migrations", f"Could not check: {exc}")

    if settings.DEBUG:
        add("WARN", "Debug mode", "DEBUG is on")
    if not settings.SESSION_COOKIE_SECURE:
        add("WARN", "Secure cookies", "Off. Fine on local http, required behind HTTPS.")

    User = get_user_model()
    enabled = set(TwoFactorProfile.objects.filter(enabled=True).values_list("user_id", flat=True))
    missing = [u.username for u in User.objects.filter(is_active=True) if u.pk not in enabled]
    if missing:
        add("WARN", "Two-factor authentication", "Not enabled for: " + ", ".join(missing))
    elif User.objects.filter(is_active=True).exists():
        add("PASS", "Two-factor authentication", "Enabled for every active user")

    age = status.heartbeat_age()
    if age is None or age > status.HEARTBEAT_MAX_AGE:
        add("WARN", "Worker and scheduler", "No recent heartbeat")
    else:
        add("PASS", "Worker and scheduler", f"Heartbeat {int(age)} seconds ago")

    info, state = status.newest_backup()
    if state != "ok" or info["age_hours"] > status.BACKUP_MAX_AGE_HOURS:
        add("WARN", "Backups", "None found or older than 36 hours")
    else:
        add("PASS", "Backups", f"Newest {info['age_hours']} hours old")

    free = status.disk_free_gb(settings.BASE_DIR)
    add("PASS" if free >= status.MIN_FREE_GB else "WARN", "Disk space", f"{free:.1f} GB free")
    add("INFO", "Broker paper orders", "ENABLED" if settings.BROKERS["ORDERS_ENABLED"] else "switched off")

    messages = run_checks(include_deployment_checks=True)
    errors = [m for m in messages if m.level >= django_checks.ERROR and m.id not in SOFT_ERRORS]
    warns = [m for m in messages if m.level >= django_checks.WARNING and m not in errors]
    if errors:
        add("FAIL", "Django deploy checks", ", ".join(sorted({m.id for m in errors})))
    if warns:
        add("WARN", "Django deploy checks", ", ".join(sorted({m.id for m in warns})))
    if not errors and not warns:
        add("PASS", "Django deploy checks")
    return rows