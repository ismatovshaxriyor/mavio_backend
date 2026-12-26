"""What a person does with publications."""

from django.http import Http404
from django.utils import timezone
from rest_framework import status

from apps.agent import lifecycle
from apps.audit.models import Action
from apps.content import approval
from apps.core.errors import APIError
from apps.products.locking import product_write
from apps.publishing import dispatch
from apps.publishing.models import Publication
from apps.publishing.models import PublicationStatus as Status


def _conflict(code, message):
    return APIError(code, message, status.HTTP_409_CONFLICT)


def _get(product, publication_id) -> Publication:
    found = (
        Publication.objects.select_for_update(of=("self",))
        .select_related("content", "version")
        .filter(pk=publication_id, product=product)
        .first()
    )
    if found is None:
        raise Http404
    return found


def _send_now(user, product, content_id, version, *, ip) -> Publication:
    """A new approval for this moment, then the same way as a scheduled post."""
    if lifecycle.is_paused(product):
        raise _conflict("agent_paused", "The agent of this product is paused.")
    approval.approve_now(user, product, content_id, ip=ip, version=version)
    publication = Publication.objects.select_related("content", "version").get(
        content_id=content_id, status=Status.SCHEDULED
    )
    dispatch.claim(publication)
    return publication


def publish_now(user, product_id, content_id, *, ip, version) -> Publication:
    with product_write(user, product_id, "content.approve") as product:
        live = Publication.objects.filter(
            product=product, content_id=content_id, status=Status.VALIDATING
        ).first()
        if live and live.version.number == version:
            return live  # asked twice
        return _send_now(user, product, content_id, version, ip=ip)


def retry(user, product_id, publication_id, *, ip) -> Publication:
    """Send again what was certainly not sent."""
    with product_write(user, product_id, "content.approve") as product:
        publication = _get(product, publication_id)
        if publication.status == Status.VALIDATING:
            return publication
        if publication.status == Status.UNCERTAIN:
            raise _conflict("publication_uncertain", "Say first whether this post was published.")
        if publication.status not in (Status.FAILED, Status.BLOCKED, Status.OVERDUE):
            raise _conflict("not_retryable", "There is nothing to send again.")
        retried = _send_now(
            user, product, publication.content_id, publication.version.number, ip=ip
        )
    return retried


def _settle(user, product, publication_id) -> Publication:
    publication = _get(product, publication_id)
    if publication.status != Status.UNCERTAIN:
        raise _conflict("not_uncertain", "This publication is not waiting for an answer.")
    publication.settled_at, publication.settled_by_name = timezone.now(), user.full_name
    return publication


def mark_published(user, product_id, publication_id, *, ip, message_id=None) -> Publication:
    with product_write(user, product_id, "content.approve") as product:
        publication = _settle(user, product, publication_id)
        dispatch.published(product, publication, message_id=message_id, user=user, ip=ip)
    return publication


def confirm_not_sent(user, product_id, publication_id, *, ip) -> Publication:
    """Sends nothing: it only makes `retry` possible."""
    with product_write(user, product_id, "content.approve") as product:
        publication = _settle(user, product, publication_id)
        publication.status, publication.failure_code = Status.FAILED, "confirmed_not_sent"
        publication.save()
        dispatch.audit(
            product,
            publication,
            Action.PUBLICATION_CONFIRMED_NOT_SENT,
            "Confirmed as not sent",
            user=user,
            ip=ip,
        )
    return publication
