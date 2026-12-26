"""Making tracked links and putting them into the text of a post.

It happens when a person asks, or in a draft Mavio writes; never at sending. The approver sees
exactly the addresses that go out. Call under the product lock.
"""

import secrets
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from django.conf import settings

from apps.content import telegram
from apps.core import safe_http
from apps.tracking.models import TrackedLink, Tracking

PATH = "/lk/"


def configured() -> str:
    """The address that short links start with; empty while no domain is decided."""
    return settings.TRACKING_BASE_URL.rstrip("/")


def short_url(link) -> str | None:
    base = configured()
    return f"{base}{PATH}{link.slug}" if base else None


def slug_of(url: str) -> str | None:
    base = configured()
    if not base or not url.startswith(base + PATH):
        return None
    return url[len(base) + len(PATH) :].split("?")[0].split("#")[0].rstrip("/") or None


def _host(url: str) -> str:
    try:
        host = safe_http.parse_url(url).host
    except safe_http.FetchError:
        return ""
    return host.removeprefix("www.")


def on_site(tracking, url: str) -> bool:
    """Only the product's own site: links elsewhere are left as written."""
    site, host = _host(tracking.destination_url), _host(url)
    return bool(site and host) and (host == site or host.endswith(f".{site}"))


def with_utm(tracking, url: str, content=None) -> str:
    """The parameters are added, never replaced: what was written stays."""
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    present = {name for name, _ in query}
    wanted = {
        "utm_source": tracking.utm_source,
        "utm_medium": tracking.utm_medium,
        "utm_campaign": tracking.utm_campaign,
        "utm_content": f"cnt-{content.number}" if content and tracking.utm_content_per_post else "",
    }
    query += [(name, value) for name, value in wanted.items() if value and name not in present]
    return urlunsplit(parts._replace(query=urlencode(query)))


def make(product, tracking, url, *, content=None, name, is_test=False) -> TrackedLink:
    """The link of this address for this post; the same one if it exists."""
    destination = with_utm(tracking, url, content)
    fields = dict(product=product, content=content, destination=destination, is_test=is_test)
    found = TrackedLink.objects.filter(**fields, enabled=True).first()
    return found or TrackedLink.objects.create(
        **fields, source_url=url, slug=secrets.token_urlsafe(8), created_by_name=name
    )


def apply(product, body: str, *, content, name: str) -> str:
    """The body with every link to the product's site tracked, as far as tracking is set up:
    short links, or without a domain the address with UTM parameters."""
    tracking = Tracking.objects.filter(product=product, enabled=True).first()
    if tracking is None:
        return body

    def change(url):
        if slug := slug_of(url):
            link = TrackedLink.objects.filter(product=product, slug=slug).first()
            if link is None or link.content_id in (None, content.pk):
                return None
            url = link.source_url  # copied from another post: this one gets its own
        if not on_site(tracking, url):
            return None
        if not configured():
            return with_utm(tracking, url, content)
        return short_url(make(product, tracking, url, content=content, name=name))

    return telegram.replace_links(body, change)


def in_body(product, body: str) -> list[TrackedLink]:
    """The tracked links a text holds."""
    slugs = [slug for url in telegram.read(body).links if (slug := slug_of(url))]
    return list(TrackedLink.objects.filter(product=product, slug__in=slugs)) if slugs else []
