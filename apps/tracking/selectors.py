"""The numbers, read from the daily counts."""

from datetime import timedelta
from zoneinfo import ZoneInfo

from django.db.models import Exists, OuterRef, Sum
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


def _with_numbers(rows):
    """What `link_clicks` needs, read together with the links: a page is one query."""
    held = Publication.objects.filter(
        product=OuterRef("product"), status__in=_OUT, version__body__contains=OuterRef("slug")
    )
    return rows.annotate(
        click_total=Sum("days__click"), test_total=Sum("days__test"), is_out=Exists(held)
    )


def link_clicks(link) -> dict:
    """For a link that came from `all_links` or `link_list`."""
    if link.is_test:
        return measured(link.test_total or 0, SOURCE)
    if not link.click_total and not link.is_out:
        return unavailable("not_published_yet", SOURCE)
    return measured(link.click_total or 0, SOURCE)


def publication_clicks(publication) -> dict:
    if publication.status not in _OUT:
        return unavailable("not_published_yet")
    held = links.in_body(publication.product, publication.version.body)
    if not held:
        return unavailable("no_tracked_link")
    return measured(_sum(ClickDaily.objects.filter(link__in=held)), SOURCE)


def all_links(product):
    return _with_numbers(TrackedLink.objects.filter(product=product))


def link_list(product):
    return all_links(product).filter(is_test=False)


def days(link, count=30):
    since = today(link.product) - timedelta(days=count - 1)
    return link.days.filter(day__gte=since).order_by("day")
