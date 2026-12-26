"""`manage.py monitor`: one JSON line per check; exit status 1 if any needs a person."""

import json
import logging
import sys

from django.core.management.base import BaseCommand

from apps.core import monitor

logger = logging.getLogger("apps.core.monitor")


class Command(BaseCommand):
    help = "Check the running system."

    def add_arguments(self, parser):
        parser.add_argument("--only", default="", help="One group, e.g. heartbeat.")

    def handle(self, *args, only, **options):
        found = monitor.run(only)
        for item in found:
            self.stdout.write(json.dumps(item))
            if not item["ok"]:
                logger.error("Check failed: %s (%s)", item["check"], item["detail"])
        if not all(item["ok"] for item in found):
            sys.exit(1)
