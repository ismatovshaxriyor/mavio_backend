"""Conversations of one product. Each is its starter's own: nobody else in the team sees it."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.models import TimeStampedUUIDModel


class Role(models.TextChoices):
    USER = "user"
    ASSISTANT = "assistant"


class MessageStatus(models.TextChoices):
    PENDING = "pending"  # being answered
    COMPLETE = "complete"
    STOPPED = "stopped"  # by the person; what was written stays
    FAILED = "failed"


class Conversation(TimeStampedUUIDModel):
    product = models.ForeignKey("products.Product", models.CASCADE, related_name="+")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, models.CASCADE, related_name="+")
    title = models.CharField(max_length=120, blank=True)  # empty: nothing was said yet
    last_message_at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [
            models.Index(fields=["product", "owner", "-last_message_at"], name="chat_history")
        ]

    def __str__(self):
        return f"conversation of {self.product_id}"


class ProposalKind(models.TextChoices):
    TASK = "task"
    CONTENT = "content"
    CONTENT_CHANGE = "content_change"
    WEEKLY_PLAN = "weekly_plan"
    STRATEGY_CHANGE = "strategy_change"


class ProposalStatus(models.TextChoices):
    OPEN = "open"
    CONFIRMED = "confirmed"
    DISMISSED = "dismissed"


class Message(TimeStampedUUIDModel):
    conversation = models.ForeignKey(Conversation, models.CASCADE, related_name="messages")
    number = models.PositiveIntegerField()  # within the conversation
    role = models.CharField(max_length=9, choices=Role)
    text = models.TextField(blank=True)
    status = models.CharField(max_length=8, choices=MessageStatus, default=MessageStatus.COMPLETE)
    run = models.ForeignKey("agent.AgentRun", models.SET_NULL, null=True, related_name="+")
    # What the person attached: [{type, id, label}], checked to be of this product.
    references = models.JSONField(default=list)
    # Of an answer, all written by code: what was read, what could not be, what is not set up.
    sources = models.JSONField(default=list)
    steps = models.JSONField(default=list)  # [{label, status}]
    missing = models.JSONField(default=list)
    error_code = models.CharField(max_length=40, blank=True)

    class Meta:
        ordering = ("number",)
        constraints = [
            models.UniqueConstraint(fields=["conversation", "number"], name="chat_message_number"),
            # One turn at a time.
            models.UniqueConstraint(
                fields=["conversation"],
                condition=Q(status="pending"),
                name="chat_one_turn",
            ),
        ]

    def __str__(self):
        return f"message {self.number} of {self.conversation_id}"


class Proposal(TimeStampedUUIDModel):
    """A card: what Mavio prepared. Nothing exists until its owner confirms it."""

    # A card of a conversation (its owner's alone), or of a report's recommendation (the
    # team's, like the report).
    message = models.ForeignKey(
        Message, models.CASCADE, null=True, blank=True, related_name="proposals"
    )
    recommendation = models.ForeignKey(
        "reports.Recommendation", models.CASCADE, null=True, blank=True, related_name="cards"
    )
    product = models.ForeignKey(
        "products.Product", models.CASCADE, null=True, blank=True, related_name="+"
    )  # of a recommendation's card
    kind = models.CharField(max_length=15, choices=ProposalKind)
    status = models.CharField(max_length=9, choices=ProposalStatus, default=ProposalStatus.OPEN)
    data = models.JSONField()  # what would be created; after confirming, what was
    base = models.JSONField(default=dict)  # what it was made against, to see that it moved
    fingerprint = models.CharField(max_length=64)  # the same card is stored once
    result = models.JSONField(null=True)  # {type, id, label, run_id}
    decided_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ("created_at", "pk")
        constraints = [
            models.UniqueConstraint(fields=["message", "fingerprint"], name="chat_card_once"),
            models.CheckConstraint(
                condition=Q(message__isnull=False, recommendation__isnull=True)
                | Q(
                    message__isnull=True,
                    recommendation__isnull=False,
                    product__isnull=False,
                ),
                name="chat_card_origin",
            ),
        ]

    def __str__(self):
        return f"{self.kind} proposal of {self.message_id or self.recommendation_id}"

    @property
    def product_of(self):
        return self.product_id or self.message.conversation.product_id
