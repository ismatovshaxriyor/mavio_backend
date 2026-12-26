"""Versions of a product's marketing strategy.

Versions are never deleted on their own, and an approved one never changes: database triggers
refuse both (migration 0002). Every write happens while the product row is locked.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.models import TimeStampedUUIDModel


class VersionStatus(models.TextChoices):
    DRAFT = "draft"  # waiting for review
    ACTIVE = "active"
    SUPERSEDED = "superseded"  # was active
    ARCHIVED = "archived"  # a generated draft nobody touched, replaced by a newer one
    REJECTED = "rejected"


class Author(models.TextChoices):
    PERSON = "person"
    MAVIO = "mavio"


class StrategyVersion(TimeStampedUUIDModel):
    product = models.ForeignKey(
        "products.Product", models.CASCADE, related_name="strategy_versions"
    )
    # Shown as v{major}.{minor}: a strategy written from scratch after an approved one opens a
    # new major, everything else takes the next minor.
    major = models.PositiveSmallIntegerField()
    minor = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=10, choices=VersionStatus, default=VersionStatus.DRAFT)
    author = models.CharField(max_length=6, choices=Author)
    created_by_name = models.CharField(max_length=150)
    based_on = models.ForeignKey("self", models.RESTRICT, null=True, related_name="+")
    run_id = models.UUIDField(null=True)  # the generation that wrote it
    config = models.JSONField(default=dict)
    change_summary = models.CharField(max_length=300)
    # {section: object or null}; the shapes are in `sections`.
    content = models.JSONField(default=dict)
    complete = models.BooleanField(default=False)  # every section is there
    revision = models.PositiveIntegerField(default=1)  # for optimistic locking
    edited_at = models.DateTimeField(null=True)  # the last change by a person
    approved_at = models.DateTimeField(null=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, related_name="+"
    )
    approved_by_name = models.CharField(max_length=150, blank=True)
    approved_hash = models.CharField(max_length=64, blank=True)
    rejected_at = models.DateTimeField(null=True)
    rejected_by_name = models.CharField(max_length=150, blank=True)
    rejection_reason = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["product", "major", "minor"], name="strategy_version_number"
            ),
            models.UniqueConstraint(
                fields=["product"], condition=Q(status="active"), name="strategy_one_active"
            ),
            # A draft or rejected version carries no approval; an active or replaced one must.
            models.CheckConstraint(
                condition=Q(status__in=["draft", "rejected"], approved_at__isnull=True)
                | Q(status__in=["active", "superseded"], approved_at__isnull=False, complete=True)
                | Q(status="archived"),
                name="strategy_approval_matches_status",
            ),
        ]

    @property
    def number(self) -> str:
        return f"v{self.major}.{self.minor}"

    def __str__(self):
        return f"{self.number} of {self.product_id}"


class GenerationBrief(TimeStampedUUIDModel):
    """What a generation was asked for, and the draft it writes. A run holds only its id."""

    product = models.ForeignKey("products.Product", models.CASCADE, related_name="+")
    run_id = models.UUIDField(null=True)
    config = models.JSONField()
    requested_by_name = models.CharField(max_length=150)
    version = models.ForeignKey(StrategyVersion, models.CASCADE, null=True, related_name="+")
    # The draft as the run last left it: another revision means a person has changed it.
    draft_revision = models.PositiveIntegerField(default=0)
    # The draft holds a person's work: only its empty sections may be filled.
    keeps_sections = models.BooleanField(default=False)


class SuggestionStatus(models.TextChoices):
    PENDING = "pending"
    READY = "ready"
    ACCEPTED = "accepted"
    DISCARDED = "discarded"


class SectionSuggestion(TimeStampedUUIDModel):
    """Mavio's proposed new text of one section. Only a person puts it into the draft."""

    product = models.ForeignKey("products.Product", models.CASCADE, related_name="+")
    version = models.ForeignKey(StrategyVersion, models.CASCADE, related_name="suggestions")
    run_id = models.UUIDField(null=True)
    proposal_id = models.UUIDField(null=True)  # the chat card it was confirmed from
    section = models.CharField(max_length=20)
    instructions = models.CharField(max_length=1000)
    # What was revised: the section as the person saw it, unsaved changes included.
    base = models.JSONField()
    content = models.JSONField(null=True)
    notes = models.JSONField(default=list)  # what the reviewer should check
    status = models.CharField(
        max_length=9, choices=SuggestionStatus, default=SuggestionStatus.PENDING
    )


class PlanStatus(models.TextChoices):
    DRAFT = "draft"
    ACTIVE = "active"  # approved
    PAUSED = "paused"  # approved; its tasks do not start
    REJECTED = "rejected"
    ARCHIVED = "archived"  # a generated draft nobody touched, replaced by a newer one


APPROVED_PLANS = (PlanStatus.ACTIVE, PlanStatus.PAUSED)


class WeeklyPlan(TimeStampedUUIDModel):
    """One week, Monday to Sunday in the product's time zone, under one strategy version.
    An approved plan never changes; only pausing moves it (migration 0004)."""

    product = models.ForeignKey("products.Product", models.CASCADE, related_name="weekly_plans")
    strategy_version = models.ForeignKey(StrategyVersion, models.RESTRICT, related_name="plans")
    number = models.PositiveIntegerField()  # of the product's plans
    week_start = models.DateField()
    week_number = models.PositiveSmallIntegerField()  # within the strategy's period
    status = models.CharField(max_length=8, choices=PlanStatus, default=PlanStatus.DRAFT)
    author = models.CharField(max_length=6, choices=Author)
    created_by_name = models.CharField(max_length=150)
    run_id = models.UUIDField(null=True)
    config = models.JSONField(default=dict)
    content = models.JSONField()  # the shape is in `plan_content`
    complete = models.BooleanField(default=False)  # it has tasks
    revision = models.PositiveIntegerField(default=1)
    edited_at = models.DateTimeField(null=True)
    approved_at = models.DateTimeField(null=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, related_name="+"
    )
    approved_by_name = models.CharField(max_length=150, blank=True)
    approved_hash = models.CharField(max_length=64, blank=True)
    paused_at = models.DateTimeField(null=True)
    rejected_at = models.DateTimeField(null=True)
    rejected_by_name = models.CharField(max_length=150, blank=True)
    rejection_reason = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["product", "number"], name="plan_number"),
            models.UniqueConstraint(
                fields=["product", "week_start"],
                condition=Q(status__in=["active", "paused"]),
                name="plan_one_approved_per_week",
            ),
            models.CheckConstraint(
                condition=Q(week_start__iso_week_day=1), name="plan_week_starts_monday"
            ),
            models.CheckConstraint(
                condition=Q(status__in=["draft", "rejected"], approved_at__isnull=True)
                | Q(status__in=["active", "paused"], approved_at__isnull=False, complete=True)
                | Q(status="archived"),
                name="plan_approval_matches_status",
            ),
        ]

    def __str__(self):
        return f"plan {self.number} of {self.product_id}"


class PlanBrief(TimeStampedUUIDModel):
    """What the generation of a plan was asked for, and the draft it writes."""

    product = models.ForeignKey("products.Product", models.CASCADE, related_name="+")
    strategy_version = models.ForeignKey(StrategyVersion, models.CASCADE, related_name="+")
    week_start = models.DateField()
    run_id = models.UUIDField(null=True)
    proposal_id = models.UUIDField(null=True)  # the chat card it was confirmed from
    config = models.JSONField()
    requested_by_name = models.CharField(max_length=150)
    plan = models.ForeignKey(WeeklyPlan, models.CASCADE, null=True, related_name="+")
    draft_revision = models.PositiveIntegerField(default=0)
