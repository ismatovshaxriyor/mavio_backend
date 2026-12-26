from datetime import timedelta

from django.utils import timezone

from apps.content import approval, services
from apps.content.models import Content
from apps.publishing import dispatch
from apps.publishing.models import Publication, PublicationAttempt
from tests.product_helpers import connect_channel

BODY = "A <b>short</b> note about our release pages."


def make_post(owner, product, body=BODY, **fields) -> Content:
    connect_channel(product)
    return services.create(owner, product.pk, title="Post", body=body, **fields)


def schedule(owner, product, content, days=1) -> Publication:
    approval.approve(
        owner,
        product.pk,
        content.pk,
        ip=None,
        version=content.versions.count(),
        scheduled_at=timezone.now() + timedelta(days=days),
    )
    return Publication.objects.get(content=content, status="scheduled")


def due(publication, minutes=0) -> Publication:
    """Its time is now, or `minutes` ago."""
    Publication.objects.filter(pk=publication.pk).update(
        scheduled_at=timezone.now() - timedelta(minutes=minutes, seconds=1)
    )
    return publication


def tick(deliver) -> None:
    with deliver():
        dispatch.tick()


def age_attempt() -> None:
    PublicationAttempt.objects.filter(finished_at=None).update(
        started_at=timezone.now() - dispatch.ATTEMPT_EXPIRES - timedelta(seconds=1)
    )
