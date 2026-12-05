from django.core.management.base import BaseCommand, CommandError

from market_scanner.scan import ScanAlreadyRunning, run_scan


class Command(BaseCommand):
    help = "Run a market scan now, in this process (no Celery needed)."

    def add_arguments(self, parser):
        parser.add_argument("--top-n", type=int, default=None)
        parser.add_argument("--markets", default="", help="Comma-separated, for example forex,crypto")

    def handle(self, *args, **options):
        markets = [m.strip() for m in options["markets"].split(",") if m.strip()] or None
        try:
            run = run_scan(trigger="manual", top_n=options["top_n"], markets=markets)
        except ScanAlreadyRunning as exc:
            raise CommandError(str(exc))

        self.stdout.write(f"Scan #{run.id} {run.status}: {run.screened} screened, {run.analysed} analysed, "
                          f"{run.skipped} skipped, {run.errors} errors")
        for r in run.results.select_related("instrument").order_by("rank", "id"):
            score = "--" if r.prescreen_score is None else f"{r.prescreen_score:.2f}"
            rank = "-" if r.rank is None else r.rank
            extra = r.action or r.detail
            self.stdout.write(f"  {rank:>2}  {r.instrument.symbol:<8} {r.status:<9} score {score}  {extra}")