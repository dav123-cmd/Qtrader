from django.core.management.base import BaseCommand

from accounts.crypto import rotate_token
from accounts.models import StoredSecret, TwoFactorProfile


class Command(BaseCommand):
    help = "Re-encrypt stored secrets with the first key in FIELD_ENCRYPTION_KEY (put the new key first, old key after a comma)."

    def handle(self, *args, **options):
        n = 0
        for row in StoredSecret.objects.all():
            row.ciphertext = rotate_token(row.ciphertext)
            row.save(update_fields=["ciphertext"])
            n += 1
        for p in TwoFactorProfile.objects.all():
            changed = []
            for field in ("secret_encrypted", "pending_secret_encrypted"):
                if getattr(p, field):
                    setattr(p, field, rotate_token(getattr(p, field)))
                    changed.append(field)
            if changed:
                p.save(update_fields=changed)
                n += 1
        self.stdout.write(f"Re-encrypted {n} records. You can now remove the old key from .env.")