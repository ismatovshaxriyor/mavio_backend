"""What AI costs, for the operator: aggregated in the database, over every workspace.

Times are UTC, as a provider's invoice counts them; a workspace's budget month follows its own
time zone, so the two can differ around the turn of a month. One "call" is one billed attempt.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from django.db.models import Count, Max, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.usage.models import PlatformRecord, UsageRecord, UsageStatus

ZERO = Decimal(0)
PLACES = Decimal("0.00000001")
PERIODS = {
    "today": "Today",
    "7d": "Last 7 days",
    "this_month": "This month",
    "month": "A month",
    "range": "From - to",
}
GROUPS = {
    "credential": ("Provider and credential", ("adapter", "credential_id")),
    "model": ("Model", ("model_id", "adapter", "credential_id")),
    "job": ("Job", ("job",)),
    "workspace": ("Workspace", ("workspace_id", "workspace__name")),
    "product": ("Product", ("workspace__name", "product_id", "product__name", "product_name")),
    "day": ("Day (UTC)", ("day",)),
}
TOKENS = (
    "input_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "output_tokens",
    "image_tokens",
    "images",
)
SUMMED = ("calls", *TOKENS, "cost", "inexact", "fallbacks", "duration_total", "timed")


@dataclass(frozen=True)
class Range:
    start: datetime
    end: datetime  # exclusive

    @property
    def last_day(self) -> date:
        return (self.end - timedelta(days=1)).date()


def next_month(day: date) -> date:
    return date(day.year + day.month // 12, day.month % 12 + 1, 1)


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=UTC)


def period_of(period: str, *, month: str = "", start: str = "", end: str = "") -> Range:
    """Raises ValueError for a month or a date that cannot be read."""
    today = timezone.now().astimezone(UTC).date()
    first, last = today, today
    if period == "7d":
        first = today - timedelta(days=6)
    elif period == "this_month":
        first = today.replace(day=1)
    elif period == "month":
        first = datetime.strptime(month, "%Y-%m").date()
        last = next_month(first) - timedelta(days=1)
    elif period == "range":
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        if last < first:
            raise ValueError("The end is before the start.")
    elif period != "today":
        raise ValueError("Unknown period.")
    if last == date.max:
        raise ValueError("The end is too late.")
    return Range(_midnight(first), _midnight(last + timedelta(days=1)))


def within(queryset, window: Range):
    return queryset.filter(created_at__gte=window.start, created_at__lt=window.end)


def _aggregates(*, workspaces: bool) -> dict:
    values = {name: Sum(name, default=0) for name in TOKENS}
    values |= {
        "calls": Count("pk"),
        "cost": Sum("cost", default=ZERO),
        "inexact": Count("pk", filter=~Q(status=UsageStatus.RECORDED)),
        "duration_total": Sum("duration_ms", default=0),
        "timed": Count("duration_ms"),
        "latest_name": Max("credential_name"),
    }
    if workspaces:
        values["fallbacks"] = Count("pk", filter=Q(fallback=True))
    return values


def _finished(row: dict) -> dict:
    calls = row["calls"]
    row["average_cost"] = (row["cost"] / calls).quantize(PLACES) if calls else None
    row["inexact_share"] = round(row["inexact"] * 100 / calls, 1) if calls else None
    row["average_ms"] = round(row["duration_total"] / row["timed"]) if row["timed"] else None
    return row


def _label(group: str, row: dict) -> str:
    credential = row["latest_name"] or "unknown credential"
    if group == "credential":
        return f"{row['adapter'] or 'unknown provider'}: {credential}"
    if group == "model":
        return f"{row['model_id']} ({row['adapter'] or 'unknown provider'}: {credential})"
    if group == "job":
        return row["job"] or "unknown"
    if group == "workspace":
        return row["workspace__name"]
    if group == "product":
        name = row["product__name"] or row["product_name"]
        if not name:
            name = "(no product)"
        elif row["product_id"] is None:
            name += " (deleted)"
        return f"{row['workspace__name']} / {name}"
    return row["day"].isoformat()


def build(window: Range, group: str) -> dict:
    """{rows, platform, total}. The total is the sum of the rows and the platform line."""
    records = within(UsageRecord.objects.all(), window)
    if group == "day":
        records = records.annotate(day=TruncDate("created_at", tzinfo=UTC))
    keys = GROUPS[group][1]
    rows = [
        _finished({**row, "label": _label(group, row)})
        for row in records.values(*keys).annotate(**_aggregates(workspaces=True)).order_by(*keys)
    ]
    if group != "day":
        rows.sort(key=lambda row: -row["cost"])
    platform = within(PlatformRecord.objects.all(), window).aggregate(
        **_aggregates(workspaces=False)
    )
    platform = _finished({**platform, "fallbacks": 0, "label": "Platform (credential checks)"})
    total = {name: sum((row[name] for row in [*rows, platform]), 0) for name in SUMMED}
    total["cost"] = sum((row["cost"] for row in [*rows, platform]), ZERO)
    return {"rows": rows, "platform": platform, "total": _finished({**total, "label": "Total"})}


def by_day(window: Range) -> dict[date, tuple[Decimal, int]]:
    """Cost and calls of each UTC day that has any, platform spending included."""
    days = {}
    for model in (UsageRecord, PlatformRecord):
        found = (
            within(model.objects.all(), window)
            .annotate(day=TruncDate("created_at", tzinfo=UTC))
            .values("day")
            .annotate(cost=Sum("cost"), calls=Count("pk"))
            .order_by("day")
        )
        for row in found:
            cost, calls = days.get(row["day"], (ZERO, 0))
            days[row["day"]] = (cost + row["cost"], calls + row["calls"])
    return days
