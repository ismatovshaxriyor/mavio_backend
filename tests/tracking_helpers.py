from datetime import timedelta

from django.core.cache import cache
from django.utils import timezone

from apps.tracking import services
from apps.tracking.models import TrackedLink
from tests.agent_helpers import url
from tests.publishing_helpers import make_post

BASE = "http://go.test"
SITE = "https://shop.example.com"


def turn_on(owner, product, destination=SITE, **fields):
    values = {
        "enabled": True,
        "destination_url": destination,
        "utm_source": "telegram",
        "utm_medium": "social",
        "utm_campaign": "",
        "utm_content_per_post": True,
        **fields,
    }
    return services.save(owner, product.pk, ip=None, **values)


def ago(minutes):
    return timezone.now() - timedelta(minutes=minutes)


def published_link(owner, client, product, deliver, path="/a"):
    """A short link in a post that is out."""
    turn_on(owner, product)
    content = make_post(owner, product, body=f"Open {SITE}{path}")
    client.post(url(product, f"/content/{content.pk}/track-links"), {"version": 1})
    with deliver():
        client.post(url(product, f"/content/{content.pk}/publish"), {"version": 2})
    cache.clear()
    return TrackedLink.objects.get(content=content), content
