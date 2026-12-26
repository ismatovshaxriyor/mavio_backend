"""Writes. Only the owner changes a conversation; asking needs `content.edit`."""

from contextlib import contextmanager

from django.db.models import Max
from django.utils import timezone
from rest_framework import status

from apps.agent import services as agent
from apps.agent.models import ACTIVE_STATUSES, CHAT_TURN, Trigger
from apps.chat import reading, selectors
from apps.chat.models import Conversation, Message, MessageStatus, Role
from apps.core.errors import APIError
from apps.core.ratelimit import hit
from apps.products.locking import product_write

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


def delete(user, product_id, conversation_id) -> None:
    """The thread goes; what was made from it, and what it cost, stays."""
    with _owned(user, product_id, conversation_id) as (_, conversation):
        _stop(user, product_id, conversation)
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
