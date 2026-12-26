"""The numbers, read from the daily counts."""

from datetime import timedelta
from zoneinfo import ZoneInfo

from django.db.models import Sum
from django.utils import timezone

from apps.core.metrics import measured, not_configured, unavailable
from apps.publishing.models import Publication
from apps.publishing.models import PublicationStatus as Sent
from apps.tracking import links
from apps.tracking.models import ClickDaily, TrackedLink, Tracking

SOURCE = "mavio_link_tracker"
_OUT = (Sent.PUBLISHED, Sent.UNCERTAIN)


def today(product):
    return timezone.now().astimezone(ZoneInfo(product.timezone)).date()


def _sum(rows, field="click") -> int:
    return rows.aggregate(total=Sum(field))["total"] or 0


def _any_link_out(product) -> bool:
    base = links.configured()
    bodies = Publication.objects.filter(product=product, status__in=_OUT)
    if base:
        return bodies.filter(version__body__contains=base + links.PATH).exists()
    return ClickDaily.objects.filter(product=product, click__gt=0).exists()


def product_clicks(product, since=None) -> dict:
    """Clicks on all the product's links, from `since` (a day) on."""
    rows = ClickDaily.objects.filter(product=product)
    if not _any_link_out(product):
        if not links.configured():
            return not_configured("no_tracking_domain")
        if not Tracking.objects.filter(product=product, enabled=True).exists():
            return not_configured("tracking_off")
        return unavailable("no_published_link", SOURCE)
    if since:
        rows = rows.filter(day__gte=since)
    return measured(_sum(rows), SOURCE)


def link_clicks(link) -> dict:
    if link.is_test:
        return measured(_sum(link.days.all(), "test"), SOURCE)
    days = link.days.all()
    if not _sum(days) and not _is_out(link):
        return unavailable("not_published_yet", SOURCE)
    return measured(_sum(days), SOURCE)


def _is_out(link) -> bool:
    return Publication.objects.filter(
        product_id=link.product_id, status__in=_OUT, version__body__contains=link.slug
    ).exists()


def publication_clicks(publication) -> dict:
    if publication.status not in _OUT:
        return unavailable("not_published_yet")
    held = links.in_body(publication.product, publication.version.body)
    if not held:
        return unavailable("no_tracked_link")
    return measured(_sum(ClickDaily.objects.filter(link__in=held)), SOURCE)


def goal_value(goal) -> dict:
    """What a goal has reached: in this week, or since the goal was made."""
    if goal.kpi != "tracked_clicks":
        return unavailable("no_entries" if goal.kpi == "manual" else "not_measured_yet")
    if goal.cadence == "weekly":
        day = today(goal.product)
        since = day - timedelta(days=day.weekday())
    else:
        since = goal.created_at.astimezone(ZoneInfo(goal.product.timezone)).date()
    return product_clicks(goal.product, since)


def link_list(product):
    return TrackedLink.objects.filter(product=product, is_test=False).select_related("content")


def days(link, count=30):
    since = today(link.product) - timedelta(days=count - 1)
    return link.days.filter(day__gte=since).order_by("day")
