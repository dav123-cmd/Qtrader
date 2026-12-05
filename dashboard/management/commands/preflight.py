from django.core.management.base import BaseCommand, CommandError

from dashboard import preflight


class Command(BaseCommand):
    help = "Pre-deployment checks. Exits with an error if any check FAILS."

    def handle(self, *args, **options):
        rows = preflight.collect()
        for level, label, detail in rows:
            self.stdout.write(f"[{level}] {label}" + (f": {detail}" if detail else ""))
        failed = [r for r in rows if r[0] == "FAIL"]
        if failed:
            raise CommandError(f"{len(failed)} check(s) failed.")
        self.stdout.write("Preflight complete.")