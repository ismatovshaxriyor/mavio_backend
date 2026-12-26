"""How a task changes state. Nothing here approves anything, so the pipelines may use it.

A task that waits (planned, scheduled, waiting for approval, blocked) is in the state its data
says (`resting`); `settle` puts all of a product's waiting tasks there after any change.
Call every function under the product lock.
"""

from django.db.models import F
from django.utils import timezone
from rest_framework import status

from apps.core.errors import APIError
from apps.tasks.models import (
    CLOSED,
    AssigneeType,
    Task,
    TaskDependency,
    TaskEvent,
    TaskStatus,
    TaskType,
)

S = TaskStatus
WAITING = (S.PLANNED, S.SCHEDULED, S.WAITING, S.BLOCKED)
# The only changes of state there are. Anything else is 409 `transition_not_allowed`.
TRANSITIONS = {
    S.PLANNED: {S.SCHEDULED, S.WAITING, S.BLOCKED, S.IN_PROGRESS, S.CANCELLED},
    S.SCHEDULED: {S.PLANNED, S.WAITING, S.BLOCKED, S.IN_PROGRESS, S.CANCELLED},
    S.WAITING: {S.PLANNED, S.SCHEDULED, S.BLOCKED, S.CANCELLED},
    S.BLOCKED: {S.PLANNED, S.SCHEDULED, S.WAITING, S.CANCELLED},
    S.IN_PROGRESS: {
        S.COMPLETED,
        S.FAILED,
        S.PLANNED,
        S.SCHEDULED,
        S.WAITING,
        S.BLOCKED,
        S.CANCELLED,
    },
    S.FAILED: {S.PLANNED, S.SCHEDULED, S.WAITING, S.BLOCKED, S.CANCELLED},
    S.COMPLETED: set(),
    S.CANCELLED: set(),
}
# A task that writes or reads a post is done when the post is approved.
DONE_BY_APPROVAL = (TaskType.CONTENT_CREATION, TaskType.CONTENT_REVIEW)


def awaiting_review(task) -> bool:
    return task.posts.filter(approval=None, submitted_version=F("current_version")).exists()


def resting(task, blocked: bool) -> str:
    if blocked:
        return S.BLOCKED
    if task.pk and task.type != TaskType.PUBLISHING and awaiting_review(task):
        return S.WAITING
    if task.scheduled_at is None:
        return S.PLANNED
    if task.requires_approval and task.approved_for != task.scheduled_at:
        return S.WAITING
    return S.SCHEDULED


def move(task, to, action, actor_name) -> None:
    """The one place a state changes. Saves the task."""
    before = task.status
    if to != before:
        if to not in TRANSITIONS[before]:
            raise APIError(
                "transition_not_allowed",
                "The task cannot go from its state to that one.",
                status.HTTP_409_CONFLICT,
                {"status": before},
            )
        task.status = to
    task.version += 1
    task.save()
    TaskEvent.objects.create(
        task=task, action=action, from_status=before, to_status=to, actor_name=actor_name
    )


def blocked_ids(product) -> set:
    """Tasks with a dependency that is not completed."""
    return set(
        TaskDependency.objects.filter(task__product=product)
        .exclude(depends_on__status=S.COMPLETED)
        .values_list("task_id", flat=True)
    )


def settle(product) -> None:
    blocked = blocked_ids(product)
    for task in Task.objects.filter(product=product, status__in=WAITING):
        state = resting(task, task.pk in blocked)
        if state != task.status:
            move(task, state, "updated", "Mavio")


def post_changed(product, task_id, actor_name) -> None:
    """A post of the task was submitted, sent back or approved."""
    task = Task.objects.get(pk=task_id)
    if task.status == S.IN_PROGRESS and awaiting_review(task):
        move(task, S.WAITING, "submitted", actor_name)
    settle(product)


def work_approved(product, task_id, actor_name) -> None:
    """The post of a writing or review task is approved: the task is done, unless something
    else still holds it."""
    settle(product)
    task = Task.objects.get(pk=task_id)
    if task.type not in DONE_BY_APPROVAL:
        return
    if task.status in (S.PLANNED, S.SCHEDULED):
        move(task, S.IN_PROGRESS, "started", actor_name)
    if task.status == S.IN_PROGRESS:
        task.completed_at = timezone.now()
        move(task, S.COMPLETED, "completed", actor_name)
        settle(product)


def work_published(product, task_id, actor_name) -> None:
    """A publishing task is done when its post is out."""
    task = Task.objects.get(pk=task_id)
    if task.type != TaskType.PUBLISHING:
        return
    if task.status in (S.PLANNED, S.SCHEDULED, S.WAITING, S.BLOCKED, S.FAILED):
        if task.status in (S.WAITING, S.BLOCKED, S.FAILED):
            move(task, S.PLANNED, "resumed", actor_name)
        move(task, S.IN_PROGRESS, "started", actor_name)
    if task.status == S.IN_PROGRESS:
        task.completed_at = timezone.now()
        move(task, S.COMPLETED, "completed", actor_name)
        settle(product)


def is_mavios_writing(task) -> bool:
    return task.type == TaskType.CONTENT_CREATION and task.assignee_type == AssigneeType.MAVIO


def mavio_started(task) -> None:
    if is_mavios_writing(task) and task.status in (S.PLANNED, S.SCHEDULED):
        move(task, S.IN_PROGRESS, "started", "Mavio")


def mavio_resumed(product, task_id) -> None:
    """A run for the task goes on after a failure."""
    task = Task.objects.filter(pk=task_id, product=product).first()
    if task is None or task.status != S.FAILED or not is_mavios_writing(task):
        return
    move(task, resting(task, task.pk in blocked_ids(product)), "retried", "Mavio")
    mavio_started(task)


def mavio_ended(product, task_id, outcome) -> None:
    """A run that writes for the task ended: "failed", "cancelled" or anything that wrote."""
    task = Task.objects.filter(pk=task_id, product=product).first()
    if task is None or task.status in CLOSED or not is_mavios_writing(task):
        return
    if outcome == "failed":
        if task.status == S.IN_PROGRESS:
            move(task, S.FAILED, "failed", "Mavio")
    elif outcome == "cancelled":
        if task.status == S.IN_PROGRESS:
            move(task, resting(task, task.pk in blocked_ids(product)), "attempt_stopped", "Mavio")
    elif task.status == S.FAILED:
        # A retry succeeded: the draft waits for a person, as after a first attempt.
        move(task, resting(task, task.pk in blocked_ids(product)), "retried", "Mavio")
        mavio_started(task)
    settle(product)
