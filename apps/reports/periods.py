"""A range of days in the product's time zone, and the equal range before it."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from rest_framework.exceptions import ValidationError

from apps.tasks import times

DEFAULT_DAYS = 7
MAX_DAYS = 366


@dataclass(frozen=True)
class Period:
    first: date
    last: date
    start: datetime  # UTC; the first moment of `first`
    end: datetime  # UTC; the first moment after `last`

    @property
    def days(self) -> int:
        return (self.last - self.first).days + 1

    def as_data(self) -> dict:
        return {"from": self.first.isoformat(), "to": self.last.isoformat()}


def period(product, first: date, last: date) -> Period:
    """Days are the product's own: one that the clocks change is 23 or 25 hours long."""
    start, end = times.day_bounds(product, first, last)
    return Period(first, last, start, end)


def chosen(product, first: date | None = None, last: date | None = None) -> Period:
    """What was asked for; by default the last seven days, today included."""
    today = times.today(product)
    last = last or today
    first = first or last - timedelta(days=DEFAULT_DAYS - 1)
    if first > last:
        raise ValidationError({"from": ["Must not be after the end."]})
    if last > today:
        raise ValidationError({"to": ["Days that have not come cannot be reported."]})
    if first.year < 2000 or (last - first).days >= MAX_DAYS:
        raise ValidationError({"from": [f"Choose at most {MAX_DAYS} days."]})
    return period(product, first, last)


def before(product, current: Period) -> Period:
    last = current.first - timedelta(days=1)
    return period(product, last - timedelta(days=current.days - 1), last)
