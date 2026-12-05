from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from accounts import two_factor
from accounts.audit import audit


class Command(BaseCommand):
    help = "Turn off two-factor authentication for a user (lost phone and recovery codes)."

    def add_arguments(self, parser):
        parser.add_argument("username")

    def handle(self, *args, **options):
        user = get_user_model().objects.filter(username=options["username"]).first()
        if user is None:
            raise CommandError("User not found.")
        two_factor.reset_for_user(user)
        audit(user, "2fa_reset_by_admin", "Reset from the command line")
        self.stdout.write(f"Two-factor authentication reset for {user.username}. Set it up again at /settings/.")