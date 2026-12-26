"""The budget month: a calendar month in the workspace's time zone, daylight saving included."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Period:
    start: datetime
    end: datetime
    month: date


def _month_start(day: date, zone: ZoneInfo) -> datetime:
    return datetime(day.year, day.month, 1, tzinfo=zone).astimezone(UTC)


def _next_month(day: date) -> date:
    return date(day.year + day.month // 12, day.month % 12 + 1, 1)


def month_period(month: date, zone_name: str) -> Period:
    zone = ZoneInfo(zone_name)
    return Period(_month_start(month, zone), _month_start(_next_month(month), zone), month)


def current(budget, zone_name: str, now: datetime) -> Period:
    """The period `now` falls in.

    A stored period runs to its end whatever happens to the workspace's time zone. The next one
    starts exactly there and takes the zone of that moment, so no spending is counted twice or
    forgotten, and nobody can start a month early.
    """
    if budget is not None and budget.period_end and now < budget.period_end:
        return Period(budget.period_start, budget.period_end, budget.month)
    zone = ZoneInfo(zone_name)
    local = now.astimezone(zone)
    start = _month_start(local, zone)
    month = date(local.year, local.month, 1)
    if budget is not None and budget.period_end and budget.period_end > start:
        start = budget.period_end
        # A period that begins within hours of a month boundary belongs to the month after it.
        month = (start + timedelta(days=15)).astimezone(zone).date().replace(day=1)
    end = _month_start(_next_month(month), zone)
    return Period(start, end, month)
