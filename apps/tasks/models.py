"""Marketing tasks. Every write happens while the product row is locked."""

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from apps.core.models import TimeStampedUUIDModel


class TaskType(models.TextChoices):
    RESEARCH = "research"
    CONTENT_CREATION = "content_creation"
    CONTENT_REVIEW = "content_review"
    PUBLISHING = "publishing"
    PERFORMANCE_ANALYSIS = "performance_analysis"
    STRATEGY_REVIEW = "strategy_review"
    MANUAL_ACTION = "manual_action"


class Priority(models.TextChoices):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class TaskStatus(models.TextChoices):
    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    WAITING = "waiting_for_approval"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


CLOSED = (TaskStatus.COMPLETED, TaskStatus.CANCELLED)


class AssigneeType(models.TextChoices):
    MAVIO = "mavio"
    USER = "user"


class Channel(models.TextChoices):
    TELEGRAM = "telegram"
    NONE = "none"


class Task(TimeStampedUUIDModel):
    product = models.ForeignKey("products.Product", models.CASCADE, related_name="tasks")
    number = models.PositiveIntegerField()  # per product, shown as TSK-n
    plan = models.ForeignKey(
        "strategy.WeeklyPlan", models.RESTRICT, null=True, related_name="tasks"
    )
    plan_key = models.CharField(max_length=20, blank=True)  # of the plan's proposed task
    title = models.CharField(max_length=200)
    description = models.CharField(max_length=2000, blank=True)
    type = models.CharField(max_length=20, choices=TaskType)
    priority = models.CharField(max_length=6, choices=Priority, default=Priority.MEDIUM)
    status = models.CharField(max_length=20, choices=TaskStatus, default=TaskStatus.PLANNED)
    assignee_type = models.CharField(max_length=5, choices=AssigneeType)
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, related_name="+"
    )
    channel = models.CharField(max_length=8, choices=Channel, default=Channel.NONE)
    expected_output = models.CharField(max_length=500, blank=True)
    pillar = models.CharField(max_length=100, blank=True)
    scheduled_at = models.DateTimeField(null=True)
    deadline_at = models.DateTimeField(null=True)
    # Every change of the time needs an approval again, where one is needed at all.
    requires_approval = models.BooleanField(default=False)
    approved_for = models.DateTimeField(null=True)  # the time that was approved
    approved_by_name = models.CharField(max_length=150, blank=True)
    completed_at = models.DateTimeField(null=True)
    result_note = models.CharField(max_length=2000, blank=True)
    version = models.PositiveIntegerField(default=1)  # for optimistic locking
    created_by_name = models.CharField(max_length=150)
    proposal_id = models.UUIDField(null=True)  # the chat card it was confirmed from

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["product", "number"], name="task_number"),
            models.UniqueConstraint(
                fields=["plan", "plan_key"],
                condition=~Q(plan_key=""),
                name="task_once_per_plan_item",
            ),
            # Nothing is "scheduled" at a time nobody approved, where approval is needed.
            models.CheckConstraint(
                condition=~Q(status="scheduled")
                | Q(requires_approval=False, scheduled_at__isnull=False)
                | Q(
                    requires_approval=True,
                    approved_for__isnull=False,
                    approved_for=F("scheduled_at"),
                ),
                name="task_scheduled_time_approved",
            ),
        ]
        indexes = [
            models.Index(fields=["product", "scheduled_at"], name="task_schedule"),
            models.Index(fields=["product", "deadline_at"], name="task_deadline"),
        ]

    def __str__(self):
        return f"TSK-{self.number} of {self.product_id}"


class TaskDependency(models.Model):
    """Both tasks belong to one product (a trigger) and there is no cycle (the product lock)."""

    task = models.ForeignKey(Task, models.CASCADE, related_name="dependencies")
    depends_on = models.ForeignKey(Task, models.CASCADE, related_name="dependents")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["task", "depends_on"], name="task_dependency_once"),
            models.CheckConstraint(
                condition=~Q(task=F("depends_on")), name="task_dependency_not_itself"
            ),
        ]

    def __str__(self):
        return f"{self.task_id} needs {self.depends_on_id}"


class TaskEvent(models.Model):
    """The activity history of a task."""

    task = models.ForeignKey(Task, models.CASCADE, related_name="events")
    action = models.CharField(max_length=20)
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20)
    actor_name = models.CharField(max_length=150)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at", "pk")

    def __str__(self):
        return f"{self.action} of {self.task_id}"
