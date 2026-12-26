"""The agent of a product and what it has run.

Every write of these rows happens while the product row is locked (`lifecycle`).
"""

from datetime import time

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.choices import Language
from apps.core.models import TimeStampedUUIDModel


class AgentStatus(models.TextChoices):
    ACTIVE = "active"
    PAUSED = "paused"


class Weekday(models.TextChoices):
    MONDAY = "monday"
    TUESDAY = "tuesday"
    WEDNESDAY = "wednesday"
    THURSDAY = "thursday"
    FRIDAY = "friday"
    SATURDAY = "saturday"
    SUNDAY = "sunday"


class AgentState(TimeStampedUUIDModel):
    """Pause state and preferences of one product's agent."""

    product = models.OneToOneField("products.Product", models.CASCADE, related_name="agent")
    status = models.CharField(max_length=6, choices=AgentStatus, default=AgentStatus.ACTIVE)
    paused_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, related_name="+"
    )
    paused_at = models.DateTimeField(null=True)
    # Numbers the product's runs.
    last_run_number = models.PositiveIntegerField(default=0)
    # Blank: the workspace's default language.
    content_language = models.CharField(max_length=5, choices=Language, blank=True)
    # In the product's time zone. Stored for later: nothing is scheduled yet.
    planning_day = models.CharField(max_length=9, choices=Weekday, default=Weekday.MONDAY)
    planning_time = models.TimeField(default=time(8, 0))
    report_day = models.CharField(max_length=9, choices=Weekday, default=Weekday.MONDAY)
    report_time = models.TimeField(default=time(9, 0))
    auto_weekly_report = models.BooleanField(default=False)
    auto_content_drafts = models.BooleanField(default=False)
    auto_weekly_plan = models.BooleanField(default=False)
    notify_recommendations = models.BooleanField(default=False)

    def __str__(self):
        return f"agent of {self.product_id}"


class RunStatus(models.TextChoices):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"


ACTIVE_STATUSES = (RunStatus.QUEUED, RunStatus.RUNNING)
# A turn of a chat. It belongs to the person who asked: others neither see nor list its run.
CHAT_TURN = "chat_turn"


class Trigger(models.TextChoices):
    ONBOARDING = "onboarding"
    KNOWLEDGE_BASE = "knowledge_base"
    MANUAL = "manual"
    SCHEDULED = "scheduled"  # by the clock, for nobody in particular


class AgentRun(TimeStampedUUIDModel):
    workspace = models.ForeignKey("workspaces.Workspace", models.CASCADE, related_name="+")
    product = models.ForeignKey("products.Product", models.CASCADE, related_name="runs")
    operation = models.CharField(max_length=40)  # the pipeline's name
    title = models.CharField(max_length=200)
    trigger = models.CharField(max_length=20, choices=Trigger)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, related_name="+"
    )
    status = models.CharField(max_length=9, choices=RunStatus, default=RunStatus.QUEUED)
    input = models.JSONField(default=dict)  # ids only, never text
    number = models.PositiveIntegerField()  # per product
    ref = models.CharField(max_length=20)  # the number as it is shown
    prompt_version = models.PositiveSmallIntegerField()
    # The worker that may write. A write with another token is ignored.
    lease_token = models.UUIDField(null=True)
    lease_expires_at = models.DateTimeField(null=True)
    queued_at = models.DateTimeField()
    dispatched_at = models.DateTimeField()
    started_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)
    error_code = models.CharField(max_length=40, blank=True)
    error_stage = models.CharField(max_length=40, blank=True)
    error_details = models.JSONField(null=True)
    retryable = models.BooleanField(default=False)
    warnings = models.JSONField(default=list)  # what could not be read
    last_sequence = models.PositiveIntegerField(default=0)  # of its events

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["product", "operation"],
                # Chats keep their own rule: one turn at a time in each conversation.
                condition=Q(status__in=["queued", "running"]) & ~Q(operation="chat_turn"),
                name="agent_one_active_run",
            ),
            models.UniqueConstraint(fields=["product", "number"], name="agent_run_number"),
        ]
        indexes = [
            models.Index(fields=["product", "-created_at"], name="agent_run_product_time"),
            models.Index(
                fields=["status"],
                condition=Q(status__in=["queued", "running"]),
                name="agent_run_active",
            ),
        ]

    def __str__(self):
        return f"{self.ref} {self.operation}"


class StageStatus(models.TextChoices):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class RunStage(TimeStampedUUIDModel):
    run = models.ForeignKey(AgentRun, models.CASCADE, related_name="stages")
    position = models.PositiveSmallIntegerField()
    name = models.CharField(max_length=40)
    label = models.CharField(max_length=100)
    status = models.CharField(max_length=9, choices=StageStatus, default=StageStatus.PENDING)
    summary = models.CharField(max_length=300, blank=True)  # written by our code
    # What later stages need. Can hold site text and model output: never leaves the server.
    result = models.JSONField(null=True)
    # Fixed words our code chose for the person, such as fact keys: never model or source text.
    flags = models.JSONField(default=dict)
    attempts = models.PositiveSmallIntegerField(default=0)
    started_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)
    error_code = models.CharField(max_length=40, blank=True)
    retryable = models.BooleanField(default=False)
    input_tokens = models.PositiveIntegerField(default=0)
    cache_read_tokens = models.PositiveIntegerField(default=0)
    cache_write_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    cost = models.DecimalField(max_digits=16, decimal_places=8, default=0)

    class Meta:
        ordering = ("position",)
        constraints = [
            models.UniqueConstraint(fields=["run", "position"], name="agent_stage_position"),
        ]

    def __str__(self):
        return f"{self.name} of {self.run_id}"


class RunEvent(models.Model):
    """Append-only, gapless per run: the source of the live stream. Holds nothing internal."""

    run = models.ForeignKey(AgentRun, models.CASCADE, related_name="events")
    sequence = models.PositiveIntegerField()
    type = models.CharField(max_length=5)  # "run" or "stage"
    data = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("sequence",)
        constraints = [
            models.UniqueConstraint(fields=["run", "sequence"], name="agent_event_sequence"),
        ]

    def __str__(self):
        return f"{self.run_id} #{self.sequence}"


class ScheduledKind(models.TextChoices):
    PLAN = "weekly_plan"
    DRAFT = "content_draft"


class ScheduledAttempt(TimeStampedUUIDModel):
    """What the clock started, or why it did not. One per `key`: nothing is tried twice."""

    product = models.ForeignKey("products.Product", models.CASCADE, related_name="+")
    kind = models.CharField(max_length=13, choices=ScheduledKind)
    key = models.CharField(max_length=40)  # the planning day, or the task
    week_start = models.DateField(null=True)
    task_id = models.UUIDField(null=True)
    run_id = models.UUIDField(null=True)
    reason = models.CharField(max_length=40, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["product", "kind", "key"], name="agent_scheduled_once")
        ]

    def __str__(self):
        return f"{self.kind} {self.key}"

    @staticmethod
    def weekday_index(day) -> int:
        return Weekday.values.index(day)
