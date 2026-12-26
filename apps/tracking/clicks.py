"""Telling requests of a link apart and counting them."""

import hashlib
import hmac
import re
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import connection, transaction
from django.db.models import F
from django.utils import timezone

from apps.publishing.models import Publication
from apps.publishing.models import PublicationStatus as Sent
from apps.tracking.models import ClickDaily, ClickEvent, Kind, TrackedLink

REPEAT_WITHIN = timedelta(minutes=30)
RETENTION = timedelta(days=30)

# Fetchers that show a link, not readers.
_PREVIEW = re.compile(
    r"(?i)telegrambot|twitterbot|facebookexternalhit|facebot|whatsapp|slackbot|discordbot|"
    r"linkedinbot|skypeuripreview|vkshare|viber|pinterest|embedly|iframely|google-pagerenderer|"
    r"bingpreview|redditbot|mastodon|preview"
)
# "Cubot" is a phone maker.
_BOT = re.compile(
    r"(?i)(?<!cu)bot\b|bot[/_-]|crawl|spider|slurp|scan|monitor|headless|curl/|wget/|python-|"
    r"httpx|okhttp|go-http|java/|libwww|axios|node-fetch|lighthouse|uptime|pingdom|"
    r"google-inspectiontool|mediapartners|apis-google"
)


def classify(method: str, user_agent: str, purpose: str = "") -> str:
    if method == "HEAD":
        return Kind.HEAD
    if _PREVIEW.search(user_agent) or re.search(r"(?i)prefetch|preview|prerender", purpose):
        return Kind.PREVIEW
    if not user_agent.strip() or _BOT.search(user_agent):
        return Kind.BOT
    return Kind.CLICK


def visitor(address: str, user_agent: str, at) -> str:
    """The same for one reader on one UTC day; it cannot be turned back into either."""
    value = f"{at.date().isoformat()}|{address}|{user_agent}".encode()
    return hmac.new(settings.SECRET_KEY.encode(), value, hashlib.sha256).hexdigest()[:32]


def _is_out(link) -> bool:
    """A post holding this link is in a channel, or may be."""
    return Publication.objects.filter(
        product_id=link.product_id,
        status__in=(Sent.PUBLISHED, Sent.UNCERTAIN, Sent.DISPATCHING),
        version__body__contains=link.slug,
    ).exists()


def record(event_id, link_id, kind: str, who: str, at) -> None:
    """Write one event and add it to its day, together. Safe to run twice: the id is taken."""
    link = TrackedLink.objects.select_related("product").filter(pk=link_id).first()
    if link is None or link.product is None:
        return  # of a deleted product: it redirects, and nothing is kept
    with transaction.atomic():
        # One at a time for a visitor of a link, so that two requests cannot both be first.
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [f"{link_id}:{who}"])
        if ClickEvent.objects.filter(pk=event_id).exists():
            return
        if kind == Kind.CLICK:
            if link.is_test:
                kind = Kind.TEST
            elif not _is_out(link):
                kind = Kind.EARLY
            # Either side: a queue may hand over a later request first.
            elif ClickEvent.objects.filter(
                link=link,
                visitor=who,
                kind=Kind.CLICK,
                at__gt=at - REPEAT_WITHIN,
                at__lt=at + REPEAT_WITHIN,
            ).exists():
                kind = Kind.REPEAT
        ClickEvent.objects.create(
            pk=event_id, product=link.product, link=link, at=at, kind=kind, visitor=who
        )
        day = at.astimezone(ZoneInfo(link.product.timezone)).date()
        row, _ = ClickDaily.objects.get_or_create(
            link=link, day=day, defaults={"product": link.product}
        )
        ClickDaily.objects.filter(pk=row.pk).update(**{kind: F(kind) + 1})


def forget_old() -> None:
    """Events and their hashes go; the daily counts stay."""
    ClickEvent.objects.filter(at__lt=timezone.now() - RETENTION).delete()
