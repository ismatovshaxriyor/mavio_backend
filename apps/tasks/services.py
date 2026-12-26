"""Every change of a task, and every transition of its state, is here.

A task that waits (planned, scheduled, waiting for approval, blocked) is in the state its data
says (`_resting`); `_settle` puts all of a product's waiting tasks there after any change.
"""

from datetime import date, time

from django.db.models import Max
from django.http import Http404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.audit.models import Action
from apps.audit.services import record
from apps.core.errors import APIError
from apps.products.locking import product_write
from apps.strategy.models import PlanStatus, WeeklyPlan
from apps.tasks import times
from apps.tasks.models import (
    CLOSED,
    AssigneeType,
    Channel,
    Task,
    TaskDependency,
    TaskEvent,
    TaskStatus,
    TaskType,
)
from apps.workspaces.models import Membership
from apps.workspaces.permissions import PERMISSIONS, has_permission

S = TaskStatus
_WAITING = (S.PLANNED, S.SCHEDULED, S.WAITING, S.BLOCKED)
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
MAX_OPEN_TASKS = 500


class Scope:
    ATTEMPT = "attempt"
    TASK = "task"


def _conflict(code, message, details=None):
    return APIError(code, message, status.HTTP_409_CONFLICT, details)


def cannot_run(task) -> str | None:
    """Why nobody can start this task yet, if so. Nothing is pretended."""
    if task.type == TaskType.PUBLISHING:
        return "publishing_unavailable"
    if task.type == TaskType.CONTENT_REVIEW:
        return "content_unavailable"
    if task.assignee_type == AssigneeType.MAVIO:
        return "mavio_cannot_run"
    return None


def needs_approval(*, plan, channel, type) -> bool:
    return plan is not None or channel == Channel.TELEGRAM or type == TaskType.PUBLISHING


def _resting(task, blocked: bool) -> str:
    if blocked:
        return S.BLOCKED
    if task.scheduled_at is None:
        return S.PLANNED
    if task.requires_approval and task.approved_for != task.scheduled_at:
        return S.WAITING
    return S.SCHEDULED


def _move(task, to, action, actor_name) -> None:
    """The one place a state changes. Saves the task."""
    before = task.status
    if to != before:
        if to not in TRANSITIONS[before]:
            raise _conflict(
                "transition_not_allowed",
                "The task cannot go from its state to that one.",
                {"status": before},
            )
        task.status = to
    task.version += 1
    task.save()
    TaskEvent.objects.create(
        task=task, action=action, from_status=before, to_status=to, actor_name=actor_name
    )


def _blocked_ids(product) -> set:
    """Tasks with a dependency that is not completed."""
    return set(
        TaskDependency.objects.filter(task__product=product)
        .exclude(depends_on__status=S.COMPLETED)
        .values_list("task_id", flat=True)
    )


def _settle(product) -> None:
    blocked = _blocked_ids(product)
    for task in Task.objects.filter(product=product, status__in=_WAITING):
        state = _resting(task, task.pk in blocked)
        if state != task.status:
            _move(task, state, "updated", "Mavio")


def _get(product, task_id, version=None) -> Task:
    task = Task.objects.select_related("plan").filter(pk=task_id, product=product).first()
    if task is None:
        raise Http404
    if version is not None and task.version != version:
        raise _conflict(
            "version_conflict",
            "The task was changed meanwhile. Load it again.",
            {"version": task.version},
        )
    return task


def _check_open(task):
    if task.status in CLOSED:
        raise _conflict("task_closed", "A completed or cancelled task does not change.")


def _next_number(product) -> int:
    last = Task.objects.filter(product=product).aggregate(number=Max("number"))["number"]
    return (last or 0) + 1


def check_assignee(product, user_id):
    """A member who works on this product."""
    member = Membership.objects.filter(
        workspace_id=product.workspace_id, user_id=user_id, role__in=PERMISSIONS["content.edit"]
    ).first()
    if member is None or not (
        member.all_products or member.accesses.filter(product=product).exists()
    ):
        raise ValidationError({"assignee_id": ["Not a member who can work on this product."]})
    return member.user


def _check_person(assignee_type, assignee_id) -> None:
    if assignee_id and assignee_type != AssigneeType.USER:
        raise ValidationError({"assignee_id": ["Only a task of a user has a person."]})


def _set_dependencies(product, task, ids) -> None:
    wanted = set(ids)
    found = set(Task.objects.filter(product=product, pk__in=wanted).values_list("pk", flat=True))
    if found != wanted or task.pk in wanted:
        raise ValidationError({"depends_on": ["Only other tasks of this product."]})
    edges = {}
    others = TaskDependency.objects.filter(task__product=product).exclude(task=task)
    for dependent, needed in others.values_list("task_id", "depends_on_id"):
        edges.setdefault(dependent, set()).add(needed)
    seen, pending = set(), list(wanted)
    while pending:
        current = pending.pop()
        if current == task.pk:
            raise _conflict("dependency_cycle", "These dependencies would form a circle.")
        if current not in seen:
            seen.add(current)
            pending.extend(edges.get(current, ()))
    _write_dependencies(task, wanted)


def _write_dependencies(task, wanted) -> None:
    TaskDependency.objects.filter(task=task).exclude(depends_on_id__in=wanted).delete()
    TaskDependency.objects.bulk_create(
        [TaskDependency(task=task, depends_on_id=pk) for pk in wanted], ignore_conflicts=True
    )


def _set_time(task, scheduled_at, *, user, approve, membership) -> None:
    """Any change of the time takes the approval away; `approve` gives it again at once."""
    if scheduled_at != task.scheduled_at:
        if scheduled_at is not None and scheduled_at <= timezone.now():
            raise ValidationError({"scheduled_at": ["Must be in the future."]})
        task.scheduled_at = scheduled_at
        task.approved_for, task.approved_by_name = None, ""
    if approve:
        if not has_permission(membership.role, "content.approve"):
            raise APIError(
                "permission_denied",
                "Your role does not allow this action.",
                status.HTTP_403_FORBIDDEN,
            )
        if task.requires_approval and task.scheduled_at is not None:
            if task.scheduled_at <= timezone.now():
                raise _conflict("time_passed", "This time has passed. Choose a new one.")
            task.approved_for, task.approved_by_name = task.scheduled_at, user.full_name


def _audit(product, task, action, summary, *, user, ip, metadata=None):
    # Numbers only: titles can hold generated text.
    record(
        product.workspace,
        action,
        actor=user,
        ip=ip,
        target=task,
        target_label=f"TSK-{task.number}",
        summary=summary,
        metadata=metadata,
        product=product,
    )


def _audit_approval(product, task, *, user, ip):
    _audit(
        product,
        task,
        Action.TASK_APPROVED,
        f"Approved the time of task TSK-{task.number} of {product.name}",
        user=user,
        ip=ip,
        metadata={"scheduled_at": task.scheduled_at.isoformat()},
    )


def create(
    user,
    product_id,
    *,
    ip,
    depends_on=(),
    scheduled_at=None,
    approve=False,
    plan_id=None,
    assignee_id=None,
    **fields,
) -> Task:
    with product_write(user, product_id, "content.edit") as product:
        open_tasks = Task.objects.filter(product=product).exclude(status__in=CLOSED)
        if open_tasks.count() >= MAX_OPEN_TASKS:
            raise _conflict("task_limit_reached", "This product has too many open tasks.")
        plan = None
        if plan_id:
            plan = WeeklyPlan.objects.filter(
                pk=plan_id,
                product=product,
                status__in=(PlanStatus.ACTIVE, PlanStatus.PAUSED),
            ).first()
            if plan is None:
                raise ValidationError({"plan_id": ["Not an approved plan of this product."]})
        if assignee_id:
            _check_person(fields["assignee_type"], assignee_id)
            fields["assignee"] = check_assignee(product, assignee_id)
        task = Task(
            product=product,
            number=_next_number(product),
            plan=plan,
            created_by_name=user.full_name,
            requires_approval=needs_approval(
                plan=plan, channel=fields.get("channel"), type=fields["type"]
            ),
            **fields,
        )
        _set_time(task, scheduled_at, user=user, approve=approve, membership=product.membership)
        task.status = _resting(task, False)
        task.save()
        TaskEvent.objects.create(
            task=task, action="created", to_status=task.status, actor_name=user.full_name
        )
        if depends_on:
            _set_dependencies(product, task, depends_on)
        if task.approved_for:
            _audit_approval(product, task, user=user, ip=ip)
        _settle(product)
    return task


def edit(user, product_id, task_id, *, version, depends_on=None, **fields) -> Task:
    """Everything but the time and the state."""
    with product_write(user, product_id, "content.edit") as product:
        task = _get(product, task_id, version)
        _check_open(task)
        if fields.get("assignee_type") == AssigneeType.MAVIO:
            task.assignee = None
        if "assignee_id" in fields:
            chosen = fields.pop("assignee_id")
            _check_person(fields.get("assignee_type", task.assignee_type), chosen)
            fields["assignee"] = check_assignee(product, chosen) if chosen else None
        running = task.status == S.IN_PROGRESS
        if running and (
            depends_on is not None or {"type", "channel", "assignee_type"} & set(fields)
        ):
            raise _conflict("task_in_progress", "Stop the attempt before changing this.")
        kind = (task.type, task.channel)
        for name, value in fields.items():
            setattr(task, name, value)
        task.requires_approval = task.requires_approval or needs_approval(
            plan=None, channel=task.channel, type=task.type
        )
        if kind != (task.type, task.channel):
            # What was approved was something else.
            task.approved_for, task.approved_by_name = None, ""
        if depends_on is not None:
            _set_dependencies(product, task, depends_on)
        blocked = task.pk in _blocked_ids(product)
        state = task.status if task.status not in _WAITING else _resting(task, blocked)
        _move(task, state, "edited", user.full_name)
        _settle(product)
    return task


def schedule(user, product_id, task_id, *, ip, version, scheduled_at, approve=False) -> Task:
    """Also rescheduling, and with None taking the task off the calendar."""
    with product_write(user, product_id, "content.edit") as product:
        task = _get(product, task_id, version)
        _check_open(task)
        if task.status == S.IN_PROGRESS:
            raise _conflict("task_in_progress", "Stop the attempt before changing the time.")
        _set_time(task, scheduled_at, user=user, approve=approve, membership=product.membership)
        blocked = task.pk in _blocked_ids(product)
        _move(task, _resting(task, blocked), "scheduled", user.full_name)
        if approve and task.approved_for:
            _audit_approval(product, task, user=user, ip=ip)
    return task


def approve(user, product_id, task_id, *, ip, version) -> Task:
    with product_write(user, product_id, "content.approve") as product:
        task = _get(product, task_id)
        if task.approved_for and task.approved_for == task.scheduled_at:
            return task
        task = _get(product, task_id, version)
        _check_open(task)
        waits = task.status in (S.WAITING, S.BLOCKED) and task.requires_approval
        if not waits or task.scheduled_at is None:
            raise _conflict("nothing_to_approve", "No time of this task waits for approval.")
        if task.scheduled_at <= timezone.now():
            raise _conflict("time_passed", "This time has passed. Choose a new one.")
        task.approved_for, task.approved_by_name = task.scheduled_at, user.full_name
        blocked = task.pk in _blocked_ids(product)
        _move(task, _resting(task, blocked), "approved", user.full_name)
        _audit_approval(product, task, user=user, ip=ip)
    return task


def start(user, product_id, task_id, *, version) -> Task:
    with product_write(user, product_id, "content.edit") as product:
        task = _get(product, task_id, version)
        if task.status == S.BLOCKED:
            needed = task.dependencies.exclude(depends_on__status=S.COMPLETED)
            raise _conflict(
                "task_blocked",
                "A task it depends on is not finished.",
                {"depends_on": [str(pk) for pk in needed.values_list("depends_on_id", flat=True)]},
            )
        if task.status == S.WAITING:
            raise _conflict("approval_required", "The time of this task is not approved.")
        if reason := cannot_run(task):
            raise _conflict("task_cannot_run_yet", "This task cannot run yet.", {"reason": reason})
        if task.plan and task.plan.status == PlanStatus.PAUSED:
            raise _conflict("plan_paused", "The plan of this task is paused.")
        _move(task, S.IN_PROGRESS, "started", user.full_name)
    return task


def _end(user, product_id, task_id, *, version, to, action, note) -> Task:
    with product_write(user, product_id, "content.edit") as product:
        task = _get(product, task_id, version)
        if task.status != S.IN_PROGRESS:
            raise _conflict(
                "transition_not_allowed",
                "Only a task in progress can end.",
                {"status": task.status},
            )
        task.result_note = note
        if to == S.COMPLETED:
            task.completed_at = timezone.now()
        _move(task, to, action, user.full_name)
        _settle(product)
    return task


def complete(user, product_id, task_id, *, version, note="") -> Task:
    return _end(
        user, product_id, task_id, version=version, to=S.COMPLETED, action="completed", note=note
    )


def fail(user, product_id, task_id, *, version, note="") -> Task:
    return _end(user, product_id, task_id, version=version, to=S.FAILED, action="failed", note=note)


def retry(user, product_id, task_id, *, version) -> Task:
    with product_write(user, product_id, "content.edit") as product:
        task = _get(product, task_id, version)
        if task.status != S.FAILED:
            raise _conflict(
                "transition_not_allowed",
                "Only a failed task can be retried.",
                {"status": task.status},
            )
        blocked = task.pk in _blocked_ids(product)
        _move(task, _resting(task, blocked), "retried", user.full_name)
    return task


def dependents_of(task) -> list[Task]:
    """Open tasks that wait for this one, directly or through others."""
    edges = {}
    links = TaskDependency.objects.filter(task__product=task.product_id)
    for dependent, needed in links.values_list("task_id", "depends_on_id"):
        edges.setdefault(needed, set()).add(dependent)
    found, pending = set(), [task.pk]
    while pending:
        for pk in edges.get(pending.pop(), ()):
            if pk not in found:
                found.add(pk)
                pending.append(pk)
    return list(Task.objects.filter(pk__in=found).exclude(status__in=CLOSED).order_by("number"))


def scopes(task) -> list[str]:
    if task.status in CLOSED:
        return []
    return [Scope.ATTEMPT, Scope.TASK] if task.status == S.IN_PROGRESS else [Scope.TASK]


def cancel(user, product_id, task_id, *, ip, version, scope) -> Task:
    """`attempt` stops what is in progress and keeps the task; `task` ends it for good. Tasks
    that depend on a cancelled one stay blocked until someone changes their dependencies."""
    with product_write(user, product_id, "content.edit") as product:
        task = _get(product, task_id, version)
        _check_open(task)
        if scope not in scopes(task):
            raise _conflict("nothing_to_stop", "No attempt of this task is in progress.")
        if scope == Scope.ATTEMPT:
            blocked = task.pk in _blocked_ids(product)
            _move(task, _resting(task, blocked), "attempt_stopped", user.full_name)
        else:
            _move(task, S.CANCELLED, "cancelled", user.full_name)
            _audit(
                product,
                task,
                Action.TASK_CANCELLED,
                f"Cancelled task TSK-{task.number} of {product.name}",
                user=user,
                ip=ip,
            )
        _settle(product)
    return task


def create_from_plan(product, plan, *, user) -> int:
    """The proposed tasks of a plan that is being approved. Call under the product lock."""
    number = _next_number(product)
    created = {}
    for offset, item in enumerate(plan.content["tasks"]):
        day = date.fromisoformat(item["date"])
        task = Task(
            product=product,
            number=number + offset,
            plan=plan,
            plan_key=item["key"],
            title=item["title"],
            description=item["description"],
            type=item["type"],
            priority=item["priority"],
            assignee_type=item["assignee_type"],
            assignee_id=item["assignee_id"] if item["assignee_type"] == "user" else None,
            channel=item["channel"],
            expected_output=item["expected_output"],
            pillar=item["pillar"],
            requires_approval=True,
            created_by_name=user.full_name,
        )
        if item["time"]:
            # Approved with the plan, at exactly this time.
            task.scheduled_at = times.to_utc(product, day, times.clock(item["time"]))
            task.approved_for, task.approved_by_name = task.scheduled_at, user.full_name
        else:
            # No time is invented: the day is when it is due.
            task.deadline_at = times.to_utc(product, day, time(23, 59))
        task.status = _resting(task, False)
        task.save()
        TaskEvent.objects.create(
            task=task, action="created", to_status=task.status, actor_name=user.full_name
        )
        created[item["key"]] = task
    TaskDependency.objects.bulk_create(
        TaskDependency(task=created[item["key"]], depends_on=created[needed])
        for item in plan.content["tasks"]
        for needed in item["depends_on"]
    )
    _settle(product)
    return len(created)
