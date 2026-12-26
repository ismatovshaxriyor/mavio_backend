"""What a goal has reached and whether it is on pace.

The window: a weekly goal is judged in the current week, Monday to Sunday; a total one from the
day it was made to the end of its timeframe (none for an ongoing one). Days are the product's.

The value: clicks and published posts are counted in the window. A manual KPI is the latest
standing entry dated inside the window: each entry says what the number was on that day, so
entries are never added up. Measured and manual numbers are never mixed.

Pace: the target spread evenly over the days of the window. `on_track` if the value is at least
the share of the days that have passed, today included.
"""

from datetime import date, timedelta
from zoneinfo import ZoneInfo

from django.db.models import Sum

from apps.core.metrics import measured, unavailable
from apps.publishing.models import Publication, PublicationStatus
from apps.reports import figures
from apps.reports.definitions import LEDGER, PERSON
from apps.reports.models import KPI, Cadence, KpiEntry, Timeframe
from apps.reports.periods import period
from apps.tasks import times
from apps.tracking.models import ClickDaily

_DAYS = {Timeframe.DAYS_30: 30, Timeframe.DAYS_90: 90}


def window(goal, product, today: date) -> tuple[date, date | None]:
    if goal.cadence == Cadence.WEEKLY:
        first = times.monday(today)
        return first, first + timedelta(days=6)
    first = goal.created_at.astimezone(ZoneInfo(product.timezone)).date()
    days = _DAYS.get(goal.timeframe)
    return first, first + timedelta(days=days - 1) if days else None


def _pace(value, target, first, last, today) -> dict:
    nothing = {"percent": None, "expected": None, "pace": "not_available"}
    if value is None:
        return nothing
    percent = round(value * 100 / target, 1)
    if value >= target:
        return {"percent": percent, "expected": None, "pace": "achieved"}
    if last is None:
        return {"percent": percent, "expected": None, "pace": "no_deadline"}
    days = (last - first).days + 1
    passed = min(max((today - first).days + 1, 0), days)
    expected = round(target * passed / days, 1)
    if today > last:
        pace = "missed"
    else:
        pace = "on_track" if value >= expected else "behind"
    return {"percent": percent, "expected": expected, "pace": pace}


def progress(product, goals, *, today: date | None = None) -> dict:
    """By goal id: {current (a metric), from, to, percent, expected, pace}. A few queries
    however many goals."""
    today = today or times.today(product)
    goals = list(goals)
    kinds = {goal.kpi for goal in goals}
    basis = figures.click_basis([product])[product.pk] if KPI.TRACKED_CLICKS in kinds else None
    entries = []
    if KPI.MANUAL in kinds:
        entries = list(
            KpiEntry.objects.filter(goal__in=goals, replaced_at=None, removed_at=None).order_by(
                "-day", "-created_at"
            )
        )
    result = {}
    for goal in goals:
        first, last = window(goal, product, today)
        until = min(today, last or today)
        if goal.kpi == KPI.MANUAL:
            found = next(
                (e for e in entries if e.goal_id == goal.pk and first <= e.day <= until), None
            )
            if found is None:
                current = unavailable("no_entries", PERSON)
            else:
                current = {
                    "value": found.value,
                    "status": "manual",
                    "source": PERSON,
                    "reason": None,
                }
        elif first > until:
            current = unavailable("not_started")
        else:
            span = period(product, first, until)
            if goal.kpi == KPI.TRACKED_CLICKS:
                count = 0
                if not isinstance(basis, dict):
                    rows = ClickDaily.objects.filter(product=product, day__range=(first, until))
                    count = rows.aggregate(total=Sum("click"))["total"] or 0
                current = figures.clicks_metric(basis, count, span)
            else:
                number = Publication.objects.filter(
                    product=product,
                    status=PublicationStatus.PUBLISHED,
                    message_id__isnull=False,
                    published_at__gte=span.start,
                    published_at__lt=span.end,
                ).count()
                current = measured(number, LEDGER)
        result[goal.pk] = {
            "current": current,
            "from": first.isoformat(),
            "to": last.isoformat() if last else None,
            **_pace(current["value"], goal.target, first, last, today),
        }
    return result


def reached(goal) -> dict:
    return progress(goal.product, [goal])[goal.pk]["current"]
