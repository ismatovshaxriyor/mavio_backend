"""Rows as the product's own code would leave them, at chosen moments."""

import itertools
from datetime import UTC, datetime, time, timedelta

from django.utils import timezone

from apps.agent.models import AgentState
from apps.content import drafts
from apps.content.models import Approval
from apps.products.models import Product
from apps.publishing.models import Publication
from apps.tasks.models import Task
from apps.tracking.models import ClickDaily, TrackedLink, Tracking

BASE = "https://go.example.test"
_numbers = itertools.count(100)


def born(product, days_ago=400) -> Product:
    Product.objects.filter(pk=product.pk).update(
        created_at=timezone.now() - timedelta(days=days_ago)
    )
    product.refresh_from_db()
    # The weekly report is due as soon as the week ends, whatever day the tests run on.
    AgentState.objects.update_or_create(
        product=product, defaults={"report_day": "monday", "report_time": time(0, 0)}
    )
    return product


def at(day, hour=12) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=UTC)


def task(product, status="planned", **fields) -> Task:
    values = {
        "number": next(_numbers),
        "title": "A task",
        "type": "research",
        "assignee_type": "user",
        "created_by_name": "Owner",
    }
    return Task.objects.create(product=product, status=status, **{**values, **fields})


def link(product, slug="abcd1234") -> TrackedLink:
    Tracking.objects.get_or_create(
        product=product, defaults={"enabled": True, "destination_url": "https://example.com"}
    )
    return TrackedLink.objects.create(
        product=product,
        slug=slug,
        destination="https://example.com/?utm_source=telegram",
        source_url="https://example.com/",
        created_by_name="Owner",
    )


def clicks(a_link, day, number) -> None:
    ClickDaily.objects.create(product=a_link.product, link=a_link, day=day, click=number)


def publication(
    product, when, *, status="published", title="Post", links=(), confirmed=True
) -> Publication:
    body = " ".join(["Text", *(f"{BASE}/lk/{item.slug}" for item in links)])
    content = drafts.create(
        product,
        title=title,
        body=body,
        language="en-US",
        author="person",
        created_by_name="Owner",
        source="manual",
    )
    version = content.versions.get()
    approval = Approval.objects.create(
        content=content,
        version=version,
        content_hash="0" * 64,
        channel="telegram",
        channel_id=-1,
        scheduled_at=when,
        approver_id=content.pk,
        approved_by_name="Owner",
    )
    sent = status == "published"
    return Publication.objects.create(
        product=product,
        content=content,
        version=version,
        approval=approval,
        status=status,
        channel_id=-1,
        scheduled_at=when,
        published_at=when if sent else None,
        message_id=next(_numbers) if sent and confirmed else None,
        settled_at=when if sent and not confirmed else None,
    )
