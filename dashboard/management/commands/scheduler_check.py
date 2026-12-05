import importlib

from django.conf import settings
from django.core.cache import cache
from django.core.management.base import BaseCommand

from dashboard import status


class Command(BaseCommand):
    help = "Explain why the scheduler heartbeat is (or is not) visible to the web app."

    def add_arguments(self, parser):
        parser.add_argument("--skip-celery", action="store_true", help="Skip the live worker check.")

    def line(self, level, text):
        self.stdout.write(f"[{level}] {text}")

    def handle(self, *args, **options):
        backend = settings.CACHES["default"]["BACKEND"]
        shared = "redis" in backend.lower()
        self.line("PASS" if shared else "FAIL", f"Cache backend: {backend}" + (
            "" if shared else ". This is per-process memory, so the web app cannot see the worker's heartbeat. "
                              "Set CACHE_BACKEND=redis in .env and restart every process."))
        try:
            cache.set("scheduler_check_probe", "ok", 10)
            self.line("PASS" if cache.get("scheduler_check_probe") == "ok" else "FAIL", "Cache read and write")
        except Exception as exc:
            self.line("FAIL", f"Cache not reachable: {exc}")

        schedule = getattr(settings, "CELERY_BEAT_SCHEDULE", {})
        for key in ("hourly-scan", "heartbeat", "track-signals", "process-paper", "sync-brokers"):
            present = key in schedule
            self.line("PASS" if present else "FAIL", f"Beat entry '{key}'" + ("" if present else " is missing from CELERY_BEAT_SCHEDULE"))

        age = status.heartbeat_age()
        if age is None:
            self.line("FAIL", "No heartbeat in this cache. Is the worker running, and is beat sending 'heartbeat'?")
        else:
            self.line("PASS", f"Last heartbeat {int(age)} s ago")

        if options["skip_celery"]:
            return
        module = importlib.import_module("config.celery")
        app = getattr(module, "app", None) or getattr(module, "celery_app", None)
        if app is None:
            self.line("FAIL", "Could not find the Celery app in config/celery.py")
            return
        try:
            inspector = app.control.inspect(timeout=2)
            pong = inspector.ping()
            if not pong:
                self.line("FAIL", "No Celery worker answered. Start one: celery -A config worker -l info --pool=solo")
                return
            self.line("PASS", "Workers answering: " + ", ".join(sorted(pong)))
            tasks = {name for names in (inspector.registered() or {}).values() for name in names}
            for task in ("dashboard.tasks.heartbeat_task", "market_scanner.tasks.run_scan_task"):
                known = task in tasks
                self.line("PASS" if known else "FAIL", f"Worker knows task {task}" + ("" if known else ". Restart the worker."))
        except Exception as exc:
            self.line("FAIL", f"Could not reach the Celery broker (Redis): {exc}")