from django.core.management.base import BaseCommand

from trade_execution import service


class Command(BaseCommand):
    help = "Reconcile all broker connections (account, orders, positions)."

    def handle(self, *args, **options):
        for pk, result in service.sync_all().items():
            self.stdout.write(f"connection {pk}: {result}")