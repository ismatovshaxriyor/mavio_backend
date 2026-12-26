"""What the clock starts by itself, and only where a switch of the product says so.

Both spend money with nobody present, so both go through the ordinary checks (archived, paused,
AI configured, budget), appear as `scheduled` runs, and are written down once: a plan once per
planning moment, a draft once per task. What was skipped keeps its reason and is not tried
again. Nothing here approves or publishes.

Plans (`auto_weekly_plan`): at the latest `planning_day` and `planning_time`, a draft of the
current week, or of the coming one when the current week is nearly over (Friday or later) or
has a plan already.

Drafts (`auto_content_drafts`): for a writing task of Mavio in an active plan, `DRAFT_LEAD`
before the task's time (else its deadline), if nobody has done anything with the task.
"""

import logging
from datetime import date, timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.agent import alerts, services
from apps.agent.models import (
    ACTIVE_STATUSES,
    AgentRun,
    AgentState,
    AgentStatus,
    ScheduledAttempt,
    ScheduledKind,
)
from apps.content.models import Content, ContentBrief, PostType
from apps.content.selectors import GENERATE
from apps.content.services import MAX_CONTENT
from apps.core.choices import content_language
from apps.core.errors import APIError
from apps.products.locking import lock_product
from apps.products.models import Product, ProductStatus
from apps.strategy import plan_drafts, plans, selectors
from apps.strategy.models import PlanBrief, PlanStatus, WeeklyPlan
from apps.tasks import states, times
from apps.tasks.models import AssigneeType, Task, TaskEvent, TaskStatus, TaskType
from apps.usage.services import ensure_available

logger = logging.getLogger(__name__)

DRAFT_LEAD = timedelta(hours=48)
DRAFTS_PER_TICK = 10  # products; one draft of each
DRAFTS_PER_DAY = 5  # of one product, in any 24 hours
# From Friday on, a week is nearly over.
NEARLY_OVER = 4


def make_due() -> None:
    """One product's failure does not hold the others."""
    states_ = AgentState.objects.filter(product__status=ProductStatus.ACTIVE)
    for preferences in states_.filter(auto_weekly_plan=True).order_by("product_id"):
        _safely(plan, preferences.product_id)
    # A paused agent is left alone, so that its tasks are still there after it resumes.
    drafting = states_.filter(auto_content_drafts=True, status=AgentStatus.ACTIVE)
    left = DRAFTS_PER_TICK
    for product_id in drafting.values_list("product_id", flat=True).order_by("product_id"):
        # One at a time: a product has one writing run, and the next waits for a later tick.
        if found := _due_tasks(product_id)[:1]:
            _safely(draft, product_id, found[0])
            left -= 1
        if left <= 0:
            break


def _safely(step, *args) -> None:
    try:
        step(*args)
    except Exception as error:  # the next tick tries again
        logger.error("Automatic %s failed: %s", step.__name__, type(error).__name__)


def _slot(product, preferences, now) -> date:
    """The day of the latest planning moment that has come."""
    monday = times.monday(times.today(product))
    day = monday + timedelta(days=ScheduledAttempt.weekday_index(preferences.planning_day))
    if times.to_utc(product, day, preferences.planning_time) > now:
        day -= timedelta(days=7)
    return day


def _locked(product_id):
    lock_product(product_id)  # refuses an archived one
    return Product.objects.select_related("workspace", "agent").get(pk=product_id)


def plan(product_id) -> None:
    with transaction.atomic():
        product = _locked(product_id)
        preferences = product.agent
        if not preferences.auto_weekly_plan:
            return
        key = _slot(product, preferences, timezone.now()).isoformat()
        done = ScheduledAttempt.objects.filter(product=product, kind=ScheduledKind.PLAN, key=key)
        if done.exists():
            return
        record = ScheduledAttempt(product=product, kind=ScheduledKind.PLAN, key=key)
        today = times.today(product)
        monday = times.monday(today)
        weeks = [monday] if today.weekday() < NEARLY_OVER else []
        weeks.append(monday + timedelta(days=7))
        planned = set(
            WeeklyPlan.objects.filter(product=product, week_start__in=weeks)
            .exclude(status=PlanStatus.ARCHIVED)
            .values_list("week_start", flat=True)
        )
        record.week_start = next((week for week in weeks if week not in planned), None)
        if record.week_start is None:
            record.reason = "week_planned"
        else:
            record.run_id, record.reason = _attempt(_plan, product, record.week_start)
        record.save()


def _plan(product, week: date):
    version = selectors.active_version(product)
    if version is None:
        raise APIError("strategy_not_active", "Approve a strategy first.", 409)
    try:
        plans.week_of(product, version, week)
    except ValidationError:
        raise APIError("outside_strategy_period", "No strategy for this week.", 409) from None
    ensure_available(product)
    language = content_language(product.workspace, product.agent.content_language or None)
    brief = PlanBrief.objects.create(
        product=product,
        strategy_version=version,
        week_start=week,
        config={**plans.FIRST_WEEK, "language": language},
        requested_by_name=plan_drafts.MAVIO,
    )
    run = services.start_scheduled(
        product.pk, selectors.GENERATE_PLAN, input={"brief_id": str(brief.pk)}
    )
    PlanBrief.objects.filter(pk=brief.pk).update(run_id=run.pk)
    return run


def _attempt(start, product, what):
    """(run id, "") or (None, why not). What a refused start wrote is taken back."""
    try:
        with transaction.atomic():
            return start(product, what).pk, ""
    except APIError as error:
        alerts.unattended(product, error.code)
        return None, error.code


def _untouched(product_id):
    """Writing tasks of Mavio in an active plan that nobody has done anything with."""
    tried = ScheduledAttempt.objects.filter(product_id=product_id, kind=ScheduledKind.DRAFT)
    briefed = ContentBrief.objects.filter(product_id=product_id).values_list(
        "config__task_id", flat=True
    )
    return (
        Task.objects.filter(
            product_id=product_id,
            type=TaskType.CONTENT_CREATION,
            assignee_type=AssigneeType.MAVIO,
            plan__status=PlanStatus.ACTIVE,
            status__in=(TaskStatus.PLANNED, TaskStatus.SCHEDULED),
        )
        # Only its creation, and the state following its data. Anything else was somebody.
        .exclude(
            pk__in=TaskEvent.objects.exclude(action__in=("created", "updated")).values("task_id")
        )
        .exclude(posts__isnull=False)
        .exclude(pk__in=tried.values("task_id"))
        .exclude(pk__in=[value for value in briefed if value])
    )


def _due_tasks(product_id) -> list:
    now = timezone.now()
    since = now - timedelta(hours=24)
    made = ScheduledAttempt.objects.filter(
        product_id=product_id,
        kind=ScheduledKind.DRAFT,
        run_id__isnull=False,
        created_at__gte=since,
    ).count()
    found = []
    for task in _untouched(product_id).order_by("deadline_at", "number"):
        due = task.scheduled_at or task.deadline_at
        if due and now < due <= now + DRAFT_LEAD:
            found.append(task.pk)
    return found[: max(DRAFTS_PER_DAY - made, 0)]


def draft(product_id, task_id) -> None:
    with transaction.atomic():
        product = _locked(product_id)
        preferences = product.agent
        if not preferences.auto_content_drafts or preferences.status != AgentStatus.ACTIVE:
            return
        writing = AgentRun.objects.filter(
            product=product, operation=GENERATE, status__in=ACTIVE_STATUSES
        )
        if writing.exists():  # not the task's fault: it waits
            return
        task = _untouched(product_id).filter(pk=task_id).first()
        if task is None:  # another worker, or a person, was first
            return
        record = ScheduledAttempt(product=product, kind=ScheduledKind.DRAFT, key=str(task.pk))
        record.task_id = task.pk
        record.run_id, record.reason = _attempt(_draft, product, task)
        record.save()


def _draft(product, task):
    if Content.objects.filter(product=product).count() >= MAX_CONTENT:
        raise APIError("content_limit_reached", "This product has too many posts.", 409)
    ensure_available(product)
    states.mavio_started(task)
    language = content_language(product.workspace, product.agent.content_language or None)
    config = dict.fromkeys(("topic", "objective", "instructions"), "")
    config |= {
        "task_id": str(task.pk),
        "plan_id": str(task.plan_id),
        "pillar": task.pillar,
        "post_type": PostType.CUSTOM,
        "language": language,
    }
    brief = ContentBrief.objects.create(
        product=product, config=config, requested_by_name=plan_drafts.MAVIO
    )
    run = services.start_scheduled(product.pk, GENERATE, input={"brief_id": str(brief.pk)})
    ContentBrief.objects.filter(pk=brief.pk).update(run_id=run.pk)
    return run


def recent(product, limit=10) -> list[dict]:
    """What the clock did or skipped lately, newest first."""
    found = ScheduledAttempt.objects.filter(product=product).order_by("-created_at")[:limit]
    return [
        {
            "kind": item.kind,
            "week_start": item.week_start,
            "task_id": item.task_id,
            "run_id": item.run_id,
            "reason": item.reason or None,
            "at": item.created_at,
        }
        for item in found
    ]
