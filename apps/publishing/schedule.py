"""Keeping a publication in step with the approval of its post. Call under the product lock.

This module sends nothing, so anything may import it.
"""

from django.utils import timezone
from rest_framework import status

from apps.core.errors import APIError
from apps.notifications.models import Category
from apps.notifications.services import notify
from apps.publishing.models import Publication
from apps.publishing.models import PublicationStatus as Status

# From here on the post is out, or may be: nothing about it can be changed.
_TOO_LATE = {
    Status.DISPATCHING: ("publication_in_progress", "The post is being sent."),
    Status.UNCERTAIN: ("publication_uncertain", "Say first whether this post was published."),
    Status.PUBLISHED: ("post_published", "A published post cannot be changed."),
}

_PROBLEMS = {
    Status.FAILED: "A post could not be published",
    Status.BLOCKED: "A post was not sent",
    Status.UNCERTAIN: "Check whether a post was published",
    Status.OVERDUE: "A post missed its time",
}


def _live(content) -> Publication | None:
    """The publication of the post, locked, if it can still be changed."""
    found = (
        Publication.objects.select_for_update()
        .filter(content=content)
        .exclude(status=Status.CANCELLED)
        .first()
    )
    if found and found.status in _TOO_LATE:
        raise APIError(*_TOO_LATE[found.status], status.HTTP_409_CONFLICT)
    return found


def check_changeable(content) -> None:
    """Refuse before anything is written, once the post is out or may be."""
    _live(content)


def plan(content, approval) -> Publication:
    publication = _live(content) or Publication(product_id=content.product_id, content=content)
    publication.approval, publication.version = approval, approval.version
    publication.channel_id, publication.scheduled_at = approval.channel_id, approval.scheduled_at
    publication.status, publication.attempt_count = Status.SCHEDULED, 0
    publication.next_attempt_at = publication.claimed_at = None
    publication.failure_code = publication.failure_detail = ""
    publication.settled_at, publication.settled_by_name = None, ""
    publication.save()
    return publication


def stop(content) -> None:
    """The approval ends. Refused once the request may have left."""
    publication = _live(content)
    if publication:
        publication.status = Status.CANCELLED
        publication.save(update_fields=["status", "updated_at"])


def tell(product, publication) -> None:
    """A person has to look. Only the number of the post is said, never its text."""
    notify(
        product.workspace,
        Category.AGENT_FAILURE,
        _PROBLEMS[publication.status],
        f"CNT-{publication.content.number} of {product.name}",
        product=product,
        permission="content.approve",
        target_type="content",
        target_id=publication.content_id,
        dedupe_key="",
    )


def mark_overdue(product, publication) -> None:
    publication.status = Status.OVERDUE
    publication.next_attempt_at = None
    publication.save(update_fields=["status", "next_attempt_at", "updated_at"])
    tell(product, publication)


def mark_missed(product) -> None:
    """Before the agent resumes: what should have gone out while it was paused waits for a
    person, however short the delay."""
    missed = Publication.objects.select_for_update().filter(
        product=product,
        status__in=(Status.SCHEDULED, Status.VALIDATING),
        scheduled_at__lte=timezone.now(),
    )
    for publication in missed:
        mark_overdue(product, publication)
