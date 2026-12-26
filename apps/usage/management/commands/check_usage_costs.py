"""Recompute the cost of every record from its tokens and the rates stored with it.

Records from before rates were stored cannot be checked and are only counted. Exits with 1 if
one differs.
"""

from django.core.management.base import BaseCommand

from apps.ai.pricing import Price, Rates
from apps.ai.types import Usage
from apps.usage.models import PlatformRecord, UsageRecord


def expected(record):
    price = Price(
        Rates(
            record.input_rate,
            record.output_rate,
            record.cache_read_rate,
            record.cache_write_rate,
            record.image_rate,
            record.per_image_rate,
        )
    )
    cost = price.cost(
        Usage(
            record.input_tokens,
            record.cache_read_tokens,
            record.cache_write_tokens,
            record.output_tokens,
            record.image_tokens,
            record.images,
        )
    )
    cap = getattr(record, "cost_cap", None)
    return cost if cap is None else min(cost, cap)


class Command(BaseCommand):
    help = "Recompute every AI cost from its tokens and rates, and list the differences."

    def handle(self, *args, **options):
        checked = unknown = wrong = 0
        for model in (UsageRecord, PlatformRecord):
            for record in model.objects.order_by().iterator(chunk_size=2000):
                if record.input_rate is None:
                    unknown += 1
                    continue
                checked += 1
                if (cost := expected(record)) != record.cost:
                    wrong += 1
                    self.stdout.write(
                        f"{model.__name__} {record.pk}: recorded {record.cost}, computed {cost}"
                    )
        self.stdout.write(f"{checked} checked, {wrong} differ, {unknown} without rates.")
        if wrong:
            raise SystemExit(1)
