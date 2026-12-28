"""`manage.py rotate_secrets`: encrypt every stored secret again with the first of FERNET_KEYS."""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.ai.models import ProviderCredential
from apps.core import crypto
from apps.core.models import BackupDelivery
from apps.integrations.models import TelegramConnection

SECRETS = (
    (ProviderCredential, "encrypted_key"),
    (TelegramConnection, "token_encrypted"),
    (BackupDelivery, "token_encrypted"),
)


class Command(BaseCommand):
    help = "Encrypt the stored secrets with the newest key."

    def handle(self, *args, **options):
        # All or nothing: with a key missing, nothing is changed.
        with transaction.atomic():
            count = 0
            for model, field in SECRETS:
                for row in model.objects.select_for_update().exclude(**{field: ""}):
                    try:
                        setattr(row, field, crypto.rotate(getattr(row, field)))
                    except crypto.DecryptionError:
                        raise CommandError(
                            f"A value of {model._meta.label} cannot be read with these keys."
                        ) from None
                    row.save(update_fields=[field, "updated_at"])
                    count += 1
        self.stdout.write(f"{count} secrets were encrypted again.")
