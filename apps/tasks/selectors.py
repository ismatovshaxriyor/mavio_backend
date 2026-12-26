"""Read queries of tasks and the calendar."""

from django.db.models import Count, Prefetch, Q

from apps.content import selectors as content
from apps.tasks import times
from apps.tasks.models import CLOSED, AssigneeType, Task, TaskDependency, TaskStatus

ATTENTION = (TaskStatus.WAITING, TaskStatus.BLOCKED, TaskStatus.FAILED)
UNSCHEDULED_SHOWN = 50


def tasks(product):
    """With everything a serializer needs, in a fixed number of queries."""
    links = TaskDependency.objects.select_related("depends_on").order_by("depends_on__number")
    return (
        Task.objects.filter(product=product)
        .select_related("assignee", "plan")
        .prefetch_related(Prefetch("dependencies", links))
    )


def filtered(
    product,
    user,
    *,
    status=None,
    type=None,
    priority=None,
    plan_id=None,
    assignee=None,
    attention=False,
):
    queryset = tasks(product)
    filters = {"status": status, "type": type, "priority": priority, "plan_id": plan_id}
    queryset = queryset.filter(**{k: v for k, v in filters.items() if v is not None})
    if assignee == "me":
        queryset = queryset.filter(assignee=user)
    elif assignee == "mavio":
        queryset = queryset.filter(assignee_type=AssigneeType.MAVIO)
    if attention:
        queryset = queryset.filter(status__in=ATTENTION)
    return queryset


def summary(product, user) -> dict:
    """The counters of screen 72."""
    open_task = ~Q(status__in=CLOSED)
    return Task.objects.filter(product=product).aggregate(
        total=Count("pk"),
        completed=Count("pk", filter=Q(status=TaskStatus.COMPLETED)),
        in_progress=Count("pk", filter=Q(status=TaskStatus.IN_PROGRESS)),
        needs_attention=Count("pk", filter=Q(status__in=ATTENTION)),
        assigned_to_mavio=Count("pk", filter=open_task & Q(assignee_type=AssigneeType.MAVIO)),
        assigned_to_me=Count("pk", filter=open_task & Q(assignee=user)),
    )


def calendar(product, first, last) -> dict:
    """What has a time or a deadline on these days of the product, and what has neither."""
    start, end = times.day_bounds(product, first, last)
    alive = tasks(product).exclude(status=TaskStatus.CANCELLED)
    dated = alive.filter(
        Q(scheduled_at__gte=start, scheduled_at__lt=end)
        | Q(deadline_at__gte=start, deadline_at__lt=end)
    ).order_by("scheduled_at", "deadline_at", "number")
    unscheduled = alive.filter(scheduled_at=None).exclude(status__in=CLOSED)
    return {
        "from": first,
        "to": last,
        "timezone": product.timezone,
        "tasks": dated,
        "posts": content.scheduled(product, start, end),
        "unscheduled_count": unscheduled.count(),
        "unscheduled": unscheduled.order_by("number")[:UNSCHEDULED_SHOWN],
    }
