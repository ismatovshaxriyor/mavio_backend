from django.db import models
from django.db.models import Q

from apps.core.models import TimeStampedUUIDModel


class PublicationStatus(models.TextChoices):
    SCHEDULED = "scheduled"
    VALIDATING = "validating"  # taken by the tick, nothing sent yet
    DISPATCHING = "dispatching"  # an attempt is written down and the request may have left
    PUBLISHED = "published"
    FAILED = "failed"
    BLOCKED = "blocked"  # not sent: something a person has to look at
    UNCERTAIN = "uncertain"  # may be published; never sent again by code
    OVERDUE = "overdue"
    CANCELLED = "cancelled"


class Publication(TimeStampedUUIDModel):
    """The sending of one approved post. A new approval of the same post reuses the row."""

    product = models.ForeignKey("products.Product", models.CASCADE, related_name="+")
    content = models.ForeignKey("content.Content", models.CASCADE, related_name="publications")
    version = models.ForeignKey("content.ContentVersion", models.CASCADE, related_name="+")
    approval = models.ForeignKey("content.Approval", models.CASCADE, related_name="+")
    status = models.CharField(
        max_length=11, choices=PublicationStatus, default=PublicationStatus.SCHEDULED
    )
    channel_id = models.BigIntegerField()
    scheduled_at = models.DateTimeField()
    next_attempt_at = models.DateTimeField(null=True)
    claimed_at = models.DateTimeField(null=True)
    attempt_count = models.PositiveIntegerField(default=0)  # since the approval
    failure_code = models.CharField(max_length=40, blank=True)
    failure_detail = models.CharField(max_length=200, blank=True)
    message_id = models.BigIntegerField(null=True)
    url = models.CharField(max_length=200, blank=True)
    published_at = models.DateTimeField(null=True)
    # A person's answer about an uncertain one.
    settled_at = models.DateTimeField(null=True)
    settled_by_name = models.CharField(max_length=150, blank=True)

    class Meta:
        constraints = [
            # One per post, and so also one per version: a post goes out once.
            models.UniqueConstraint(
                fields=["content"],
                condition=~Q(status="cancelled"),
                name="publication_one_live",
            ),
            models.CheckConstraint(
                condition=~Q(status="published")
                | (
                    Q(published_at__isnull=False)
                    & (Q(message_id__isnull=False) | Q(settled_at__isnull=False))
                ),
                name="publication_published_is_confirmed",
            ),
        ]
        indexes = [models.Index(fields=["status", "scheduled_at"], name="publication_due")]

    def __str__(self):
        return f"publication of {self.content_id}"


class PublicationAttempt(TimeStampedUUIDModel):
    """Written and committed before the request is made."""

    publication = models.ForeignKey(Publication, models.CASCADE, related_name="attempts")
    number = models.PositiveIntegerField()
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True)
    outcome = models.CharField(max_length=12, blank=True)
    http_status = models.PositiveIntegerField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["publication", "number"], name="attempt_number"),
            models.UniqueConstraint(
                fields=["publication"],
                condition=Q(finished_at=None),
                name="attempt_one_open",
            ),
        ]

    def __str__(self):
        return f"attempt {self.number} of {self.publication_id}"
