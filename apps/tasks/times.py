"""Days and times of a product are in its time zone; what is stored is UTC."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone


def today(product) -> date:
    return timezone.localdate(timezone=ZoneInfo(product.timezone))


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def clock(text: str) -> time:
    return time.fromisoformat(text)


def to_utc(product, day: date, at: time) -> datetime:
    """A time that the clocks skip moves forward by the skipped hour; one that happens twice is
    the first of the two."""
    return datetime.combine(day, at, tzinfo=ZoneInfo(product.timezone)).astimezone(UTC)


def day_bounds(product, first: date, last: date) -> tuple[datetime, datetime]:
    """From the start of `first` to the start of the day after `last`."""
    return (
        to_utc(product, first, time.min),
        to_utc(product, last + timedelta(days=1), time.min),
    )
