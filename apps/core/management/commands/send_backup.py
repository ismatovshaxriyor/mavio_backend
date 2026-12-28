"""`manage.py send_backup NAME SIZE < FILE`: copy an encrypted backup to the operators' chat."""

import re
import sys

from django.core.management.base import BaseCommand, CommandError

from apps.core import backup_delivery

NAME = re.compile(r"mavio-\d{8}T\d{6}Z\.backup")
MAGIC = b"MAVIOBK1"


class Command(BaseCommand):
    help = "Send a backup, read from standard input, to the chat set in the admin."

    def add_arguments(self, parser):
        parser.add_argument("name")
        parser.add_argument("size", type=int)

    def handle(self, *args, name, size, **options):
        if not NAME.fullmatch(name):
            raise CommandError("This is not the name of a backup.")
        stream = sys.stdin.buffer
        # Only what backup.py has encrypted ever leaves the server.
        if stream.peek(len(MAGIC))[: len(MAGIC)] != MAGIC:
            raise CommandError("This is not an encrypted backup.")
        failure = ""
        try:
            count = backup_delivery.deliver(name, stream, size)
        except backup_delivery.DeliveryError as error:
            failure = str(error)
        if failure:
            raise CommandError(failure)
        self.stdout.write(
            f"Sent {name} to Telegram ({count} files)." if count else "No copy is set up."
        )
