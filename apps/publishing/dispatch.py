"""Sending. The only code that publishes a post.

`tick` takes what is due; `send` does one publication in three steps:

1. Under the product lock: check everything again, write the attempt, turn `dispatching`, commit.
2. Without a lock: one request to Telegram.
3. Under the product lock: record the answer.

A worker that dies after step 1 leaves a `dispatching` row, which `tick` turns `uncertain`.
Nothing that may have left is ever sent again by code.

The approved text goes out unchanged: tracked links (phase 6b) are put into a version before it
is approved, never here.
"""

import hashlib
import logging
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.utils import timezone

from apps.agent import lifecycle
from apps.audit.models import Action, ActorType
from apps.audit.services import record
from apps.content import approval
from apps.core import crypto, files
from apps.integrations import limits, telegram
from apps.integrations import services as integrations
from apps.integrations.models import ConnectionStatus, TelegramConnection
from apps.products.locking import lock_product
from apps.products.models import ProductStatus
from apps.publishing import schedule
from apps.publishing.models import Publication, PublicationAttempt
from apps.publishing.models import PublicationStatus as Status
from apps.tasks import states

logger = logging.getLogger(__name__)

LATE_AFTER = timedelta(minutes=15)
CLAIM_EXPIRES = timedelta(minutes=5)
ATTEMPT_EXPIRES = timedelta(minutes=3)  # far longer than the client's timeouts
MAX_ATTEMPTS = 5
BACKOFF = (15, 30, 60, 120)
BATCH = 100


def claim(publication) -> None:
    """Hand the publication to a worker once the current transaction commits."""
    from apps.publishing.tasks import send_publication

    publication.status, publication.claimed_at = Status.VALIDATING, timezone.now()
    publication.save(update_fields=["status", "claimed_at", "updated_at"])
    publication_id = str(publication.pk)
    transaction.on_commit(lambda: send_publication.delay(publication_id), robust=True)


def _locked(publication_id):
    """(product, publication), both locked; (None, None) if either is gone."""
    found = Publication.objects.filter(pk=publication_id).only("product_id").first()
    if found is None:
        return None, None
    try:
        product = lock_product(found.product_id, allow_archived=True)
    except Http404:
        return None, None
    publication = (
        Publication.objects.select_for_update(of=("self",))
        .select_related("content", "version__image", "approval")
        .filter(pk=publication_id)
        .first()
    )
    return product, publication


def tick() -> None:
    _recover()
    _expire()
    now = timezone.now()
    with transaction.atomic():
        due = (
            Publication.objects.select_for_update(skip_locked=True)
            .filter(
                Q(next_attempt_at=None) | Q(next_attempt_at__lte=now),
                status=Status.SCHEDULED,
                scheduled_at__lte=now,
            )
            .order_by("scheduled_at", "pk")[:BATCH]
        )
        for publication in due:
            claim(publication)


def _expire() -> None:
    late = Publication.objects.filter(
        status=Status.SCHEDULED, scheduled_at__lt=timezone.now() - LATE_AFTER
    ).values_list("pk", flat=True)[:BATCH]
    for publication_id in list(late):
        with transaction.atomic():
            product, publication = _locked(publication_id)
            if publication and publication.status == Status.SCHEDULED:
                schedule.mark_overdue(product, publication)


def _recover() -> None:
    now = timezone.now()
    # Taken but never started: nothing was sent, so it is simply due again.
    Publication.objects.filter(status=Status.VALIDATING, claimed_at__lt=now - CLAIM_EXPIRES).update(
        status=Status.SCHEDULED, claimed_at=None, updated_at=now
    )
    stale = PublicationAttempt.objects.filter(
        finished_at=None, started_at__lt=now - ATTEMPT_EXPIRES
    ).values_list("publication_id", flat=True)[:BATCH]
    for publication_id in list(stale):
        with transaction.atomic():
            product, publication = _locked(publication_id)
            if publication and publication.status == Status.DISPATCHING:
                _finish_attempt(publication, "uncertain", None)
                _stop_at(product, publication, Status.UNCERTAIN, "worker_lost")


def audit(product, publication, action, summary, *, user=None, ip=None, **metadata) -> None:
    number = publication.content.number
    record(
        product.workspace,
        action,
        actor=user,
        actor_type=ActorType.HUMAN if user else ActorType.SYSTEM,
        ip=ip,
        target=publication.content,
        target_label=f"CNT-{number}",
        summary=f"{summary} CNT-{number} of {product.name}",
        metadata={"version": publication.version.number, **metadata},
        product=product,
    )


_EVENTS = {
    Status.FAILED: (Action.PUBLICATION_FAILED, "Could not publish"),
    Status.BLOCKED: (Action.PUBLICATION_BLOCKED, "Did not send"),
    Status.UNCERTAIN: (Action.PUBLICATION_UNCERTAIN, "Does not know whether it published"),
}


def _stop_at(product, publication, state, code, detail="") -> None:
    """Failed, blocked or uncertain: recorded, and a person is told."""
    publication.status, publication.failure_code = state, code
    publication.failure_detail, publication.next_attempt_at = detail, None
    publication.save()
    action, summary = _EVENTS[state]
    audit(product, publication, action, summary, reason=code)
    schedule.tell(product, publication)


def _wait(publication, until=None) -> None:
    publication.status, publication.claimed_at = Status.SCHEDULED, None
    publication.next_attempt_at = until
    publication.save(update_fields=["status", "claimed_at", "next_attempt_at", "updated_at"])


def _image(version) -> tuple[bytes, str] | None:
    """The approved bytes; None if what is stored is not them."""
    try:
        with files.storage().open(version.image.file, "rb") as stored:
            content = stored.read()
    except OSError:
        return None
    if hashlib.sha256(content).hexdigest() != version.image.sha256:
        return None
    return content, version.image.content_type


def _prepare(publication_id):
    """Step 1. The request to make, or None if nothing is to be sent now."""
    with transaction.atomic():
        product, publication = _locked(publication_id)
        if publication is None or publication.status != Status.VALIDATING:
            return None
        now = timezone.now()
        content, version = publication.content, publication.version
        connection = TelegramConnection.objects.filter(product=product).first()

        def blocked(code):
            _stop_at(product, publication, Status.BLOCKED, code)

        if product.status == ProductStatus.ARCHIVED:
            return blocked("product_archived")
        if now - publication.scheduled_at > LATE_AFTER:
            return schedule.mark_overdue(product, publication)
        if lifecycle.is_paused(product):
            return _wait(publication)
        if content.approval_id != publication.approval_id:
            return blocked("approval_ended")
        if reason := approval.publishable(content):
            return blocked(reason)
        if connection is None or connection.status == ConnectionStatus.DISCONNECTED:
            return blocked("channel_not_connected")
        if connection.status == ConnectionStatus.DEGRADED:
            return _wait(publication, now + timedelta(minutes=1))
        if connection.status != ConnectionStatus.CONNECTED:
            return blocked(connection.status)
        if connection.channel_id != publication.approval.channel_id:
            return blocked("channel_changed")
        if not telegram.sending_allowed():
            return blocked("sending_disabled")
        photo = None
        if version.image and not (photo := _image(version)):
            return blocked("image_unavailable")
        try:
            token = crypto.decrypt(connection.token_encrypted)
        except crypto.DecryptionError:
            return blocked("token_unreadable")
        if not limits.take(connection.channel_id):
            return _wait(publication, now + timedelta(seconds=1))

        publication.status = Status.DISPATCHING
        publication.attempt_count += 1
        publication.save(update_fields=["status", "attempt_count", "updated_at"])
        attempt = PublicationAttempt.objects.create(
            publication=publication, number=publication.attempts.count() + 1, started_at=now
        )
        fields = {"chat_id": connection.channel_id}
        if version.body:
            fields["parse_mode"] = "HTML"
            fields["caption" if photo else "text"] = version.body
        return token, "sendPhoto" if photo else "sendMessage", fields, photo, attempt.number


def send(publication_id) -> None:
    prepared = _prepare(publication_id)
    if prepared is None:
        return
    token, method, fields, photo, number = prepared
    try:
        sent = telegram.call(token, method, fields, photo)
    except telegram.TelegramError as error:
        _record_failure(publication_id, number, error)
        return
    message_id = sent.get("message_id")
    if not isinstance(message_id, int) or message_id <= 0:
        _record_failure(publication_id, number, telegram.TelegramError("unknown", status=200))
        return
    _record_sent(publication_id, number, message_id)


def _finish_attempt(publication, outcome, http_status, number=None) -> bool:
    attempts = PublicationAttempt.objects.filter(publication=publication, finished_at=None)
    if number is not None:
        attempts = attempts.filter(number=number)
    return bool(
        attempts.update(finished_at=timezone.now(), outcome=outcome, http_status=http_status)
    )


def published(product, publication, *, message_id, user=None, ip=None) -> None:
    """The post is out: the row freezes and the publishing task is done."""
    publication.status = Status.PUBLISHED
    publication.message_id, publication.published_at = message_id, timezone.now()
    publication.failure_code = publication.failure_detail = ""
    publication.next_attempt_at = None
    connection = TelegramConnection.objects.filter(product=product).first()
    if message_id and connection and connection.channel_id == publication.channel_id:
        if connection.channel_username:
            publication.url = f"https://t.me/{connection.channel_username}/{message_id}"
    publication.save()
    if publication.content.task_id:
        states.work_published(product, publication.content.task_id, "Mavio")
    action = Action.PUBLICATION_MARKED_PUBLISHED if user else Action.PUBLICATION_PUBLISHED
    audit(
        product,
        publication,
        action,
        "Marked as published" if user else "Published",
        user=user,
        ip=ip,
        message_id=message_id,
    )


def _record_sent(publication_id, number, message_id) -> None:
    with transaction.atomic():
        product, publication = _locked(publication_id)
        if publication is None:
            logger.warning("A sent publication was deleted before its answer: %s", publication_id)
            return
        _finish_attempt(publication, "sent", 200, number)
        # Also an answer that comes late: it was published, whatever was thought meanwhile.
        late = publication.status == Status.UNCERTAIN or (
            publication.failure_code == "confirmed_not_sent"
        )
        if publication.status == Status.DISPATCHING or late:
            published(product, publication, message_id=message_id)


_REFUSALS = {401: "token_rejected", 403: "permission_missing"}


def _record_failure(publication_id, number, error) -> None:
    with transaction.atomic():
        product, publication = _locked(publication_id)
        if publication is None:
            return
        outcome = {"refused": "refused", "unknown": "uncertain"}.get(error.kind, "not_sent")
        if not _finish_attempt(publication, outcome, error.status, number):
            return  # recovery already called it uncertain
        if publication.status != Status.DISPATCHING:
            return
        if error.kind == "unknown":
            _stop_at(product, publication, Status.UNCERTAIN, "no_confirmation")
        elif error.kind == "refused":
            code = _REFUSALS.get(error.status, "rejected_by_telegram")
            _stop_at(product, publication, Status.FAILED, code, error.detail)
            if error.status in _REFUSALS:
                _break_connection(product, error.status)
        elif publication.attempt_count >= MAX_ATTEMPTS:
            code = "rate_limited" if error.kind == "rate_limited" else "unreachable"
            _stop_at(product, publication, Status.FAILED, code, error.detail)
        else:
            wait = error.retry_after or BACKOFF[publication.attempt_count - 1]
            _wait(publication, timezone.now() + timedelta(seconds=wait))


def _break_connection(product, http_status) -> None:
    connection = TelegramConnection.objects.filter(product=product).first()
    state = ConnectionStatus.AUTH_FAILED if http_status == 401 else None
    state = state or ConnectionStatus.PERMISSION_MISSING
    if connection and connection.status != state and connection.token_encrypted:
        connection.status, connection.failure_code = state, _REFUSALS[http_status]
        connection.checked_at = timezone.now()
        connection.revision += 1
        connection.save()
        integrations.tell_broken(product, connection)
