"""Writes. Only the owner changes a conversation; asking needs `content.edit`."""

from contextlib import contextmanager

from django.db.models import Max
from django.utils import timezone
from rest_framework import status

from apps.agent import services as agent
from apps.agent.models import ACTIVE_STATUSES, CHAT_TURN, AgentRun, RunStage, Trigger
from apps.audit.models import Action
from apps.audit.services import record
from apps.chat import proposals, reading, selectors
from apps.chat.models import (
    Conversation,
    Message,
    MessageStatus,
    Proposal,
    ProposalStatus,
    Role,
)
from apps.core.errors import APIError
from apps.core.ratelimit import hit
from apps.products.locking import product_write
from apps.reports.models import Recommendation, RecommendationStatus

PERMISSION = "content.edit"
CREATED_PER_HOUR = 60
TITLE = 80


def create(user, product_id) -> Conversation:
    with product_write(user, product_id, PERMISSION) as product:
        hit("chat-create", str(user.pk), CREATED_PER_HOUR, 60 * 60)
        return Conversation.objects.create(product=product, owner=user)


@contextmanager
def _owned(user, product_id, conversation_id, *, allow_archived=False):
    with product_write(user, product_id, PERMISSION, allow_archived=allow_archived) as product:
        yield product, selectors.conversation(user, product, conversation_id)


def rename(user, product_id, conversation_id, *, title) -> None:
    with _owned(user, product_id, conversation_id) as (_, conversation):
        conversation.title = title
        conversation.save(update_fields=["title", "updated_at"])


def _stop(user, product_id, conversation) -> None:
    pending = conversation.messages.filter(status=MessageStatus.PENDING).select_related("run")
    for reply in pending:
        if reply.run and reply.run.status in ACTIVE_STATUSES:
            agent.cancel(user, product_id, reply.run_id)


def stop(user, product_id, conversation_id) -> None:
    """What was written so far stays. Stopping when nothing is being answered is not an error."""
    with _owned(user, product_id, conversation_id) as (_, conversation):
        _stop(user, product_id, conversation)


def _forget(conversation) -> None:
    """Drop the transcripts of turns that can no longer be retried."""
    runs = AgentRun.objects.filter(
        pk__in=conversation.messages.exclude(run=None).values("run_id"), retryable=True
    )
    RunStage.objects.filter(run__in=runs).update(result=None)
    runs.update(retryable=False)


def delete(user, product_id, conversation_id) -> None:
    """The thread goes; what was made from it, and what it cost, stays."""
    with _owned(user, product_id, conversation_id) as (_, conversation):
        _stop(user, product_id, conversation)
        _forget(conversation)
        conversation.delete()


def _attached(product, references) -> list:
    attached = []
    for item in references:
        found = reading.reference(product, item["type"], item["id"])
        if found is None:
            raise APIError(
                "validation_error",
                "An attached item does not exist.",
                details={"references": ["An attached item does not exist."]},
            )
        entry = {"type": item["type"], "id": str(item["id"]), "label": found[1]["label"]}
        if entry not in attached:
            attached.append(entry)
    return attached


def send(user, product_id, conversation_id, *, text, references=()):
    """(the person's message, the answer being written). The run is started with them, so a
    refusal of any kind leaves nothing behind."""
    with _owned(user, product_id, conversation_id) as (product, conversation):
        if conversation.messages.filter(status=MessageStatus.PENDING).exists():
            raise APIError(
                "turn_in_progress",
                "Wait for the answer, or stop it.",
                status.HTTP_409_CONFLICT,
            )
        _forget(conversation)
        last = conversation.messages.aggregate(last=Max("number"))["last"] or 0
        asked = Message.objects.create(
            conversation=conversation,
            number=last + 1,
            role=Role.USER,
            text=text,
            references=_attached(product, references),
        )
        reply = Message.objects.create(
            conversation=conversation,
            number=last + 2,
            role=Role.ASSISTANT,
            status=MessageStatus.PENDING,
        )
        run = agent.start(
            user,
            product_id,
            CHAT_TURN,
            input={"message_id": str(reply.pk)},
            trigger=Trigger.MANUAL,
        )
        reply.run = run
        reply.save(update_fields=["run", "updated_at"])
        conversation.title = conversation.title or " ".join(text.split())[:TITLE]
        conversation.last_message_at = timezone.now()
        conversation.save(update_fields=["title", "last_message_at", "updated_at"])
    return asked, reply


@contextmanager
def _card(user, proposal_id):
    """The card of its owner, as it is under the product lock."""
    product_id = selectors.proposal(user, proposal_id).product_of
    with product_write(user, product_id, PERMISSION) as product:
        # Read again: a parallel click may have decided it while this one waited.
        yield product, selectors.proposal(user, proposal_id)


def confirm(user, proposal_id, *, fields, ip) -> Proposal:
    """Make what the card shows, once. Confirming again returns what was made."""
    with _card(user, proposal_id) as (product, card):
        if card.status == ProposalStatus.CONFIRMED:
            return card
        if card.status == ProposalStatus.DISMISSED:
            raise APIError(
                "proposal_dismissed", "This card was dismissed.", status.HTTP_409_CONFLICT
            )
        if proposals.is_stale(product, card):
            raise proposals.stale_error()
        data, values = proposals.edited(card, fields)
        card.result = proposals.apply(user, product, card, data, values, ip=ip)
        card.data = data
        card.status, card.decided_at = ProposalStatus.CONFIRMED, timezone.now()
        card.save(update_fields=["result", "data", "status", "decided_at", "updated_at"])
        record(
            product.workspace,
            Action.PROPOSAL_CONFIRMED,
            actor=user,
            ip=ip,
            target=card,
            target_label=card.kind,
            summary=f"Confirmed a {card.get_kind_display().lower()} card of Mavio"
            f" in {product.name}",
            metadata={
                "kind": card.kind,
                "created_type": card.result["type"],
                "created_id": card.result["id"],
                "run_id": card.result["run_id"],
            },
            product=product,
        )
    return card


def dismiss(user, proposal_id) -> Proposal:
    with _card(user, proposal_id) as (_, card):
        if card.status == ProposalStatus.CONFIRMED:
            raise APIError(
                "proposal_confirmed", "This card was confirmed.", status.HTTP_409_CONFLICT
            )
        if card.status == ProposalStatus.OPEN:
            card.status, card.decided_at = ProposalStatus.DISMISSED, timezone.now()
            card.save(update_fields=["status", "decided_at", "updated_at"])
            # Its recommendation can be taken again.
            Recommendation.objects.filter(
                pk=card.recommendation_id, status=RecommendationStatus.TAKEN
            ).update(status=RecommendationStatus.OPEN, decided_by_name="", decided_at=None)
    return card
