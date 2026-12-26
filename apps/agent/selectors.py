"""Read queries. A run is visible to whoever may see its product."""

from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, F, Max, Prefetch, Q, Sum
from django.http import Http404
from django.utils import timezone

from apps.agent import automation, controls, lifecycle
from apps.agent.models import (
    ACTIVE_STATUSES,
    CHAT_TURN,
    AgentRun,
    AgentState,
    AgentStatus,
    RunStage,
    RunStatus,
)
from apps.content.models import Content
from apps.core.choices import content_language
from apps.strategy.models import PlanStatus, StrategyVersion, VersionStatus, WeeklyPlan
from apps.tasks.models import Task, TaskStatus
from apps.usage.models import UsageRecord
from apps.usage.selectors import TOKENS, current_period
from apps.workspaces.access import accessible_products, get_product_or_404

RECENT = timedelta(days=7)
ZERO = Decimal(0)
_STAGES = Prefetch("stages", RunStage.objects.defer("result"))
_UNFINISHED = Q(status__in=(RunStatus.FAILED, RunStatus.PARTIAL))


def _runs():
    return AgentRun.objects.select_related("requested_by").prefetch_related(_STAGES)


def _agent_runs():
    """What the agent did for the product; chats are each person's own."""
    return _runs().exclude(operation=CHAT_TURN)


def run_for(user, run_id) -> AgentRun:
    """The run with its product and the user's membership as `run.product.membership`."""
    run = _runs().filter(pk=run_id).first()
    if run is None:
        raise Http404
    run.product = get_product_or_404(user, run.product_id)
    if run.operation == CHAT_TURN and run.requested_by_id != user.pk:
        raise Http404
    return run


def runs(product, *, status=None, operation=None, start=None, end=None):
    filters = {
        "status": status,
        "operation": operation,
        "created_at__gte": start,
        "created_at__lte": end,
    }
    return _agent_runs().filter(
        product=product, **{name: value for name, value in filters.items() if value is not None}
    )


def run_usage(run) -> dict:
    records = UsageRecord.objects.filter(run_ref=str(run.pk), workspace_id=run.workspace_id)
    return records.aggregate(calls=Count("pk"), cost=Sum("cost", default=ZERO), **TOKENS)


def current_run(product) -> AgentRun | None:
    # "running" sorts after "queued".
    return (
        _agent_runs()
        .filter(product=product, status__in=ACTIVE_STATUSES)
        .order_by("-status")
        .first()
    )


def latest_run(product, operation) -> AgentRun | None:
    return AgentRun.objects.filter(product=product, operation=operation).order_by("-number").first()


def _measured(value, source):
    return {"value": value, "status": "measured", "source": source, "reason": None}


def approval_queries() -> dict:
    """By kind, what waits for a person's approval: complete strategy and weekly plan drafts,
    posts sent for review, and tasks. Filter each by product."""
    posts = Content.objects.filter(approval=None, submitted_version=F("current_version"))
    return {
        "content_approval": posts,
        "strategy_approval": StrategyVersion.objects.filter(
            status=VersionStatus.DRAFT, complete=True
        ),
        "plan_approval": WeeklyPlan.objects.filter(status=PlanStatus.DRAFT, complete=True),
        # Not the task of a post that is counted already.
        "task_approval": Task.objects.filter(status=TaskStatus.WAITING).exclude(
            pk__in=posts.exclude(task=None).values("task_id")
        ),
    }


def waiting_for_approval(products) -> dict:
    """By product id: how much waits for a person's approval."""
    totals = {}
    for queryset in approval_queries().values():
        rows = (
            queryset.filter(product__in=products)
            .values("product_id")
            .annotate(total=Count("pk"))
            .order_by()
        )
        for row in rows:
            totals[row["product_id"]] = totals.get(row["product_id"], 0) + row["total"]
    return totals


def _run_counts(products) -> dict:
    """By product id: active, completed and unfinished runs of the last 7 days, last activity."""
    since = timezone.now() - RECENT
    rows = (
        AgentRun.objects.filter(product__in=products)
        .exclude(operation=CHAT_TURN)
        .values("product_id")
        .annotate(
            active=Count("pk", filter=Q(status__in=ACTIVE_STATUSES)),
            completed=Count("pk", filter=Q(status=RunStatus.COMPLETED, finished_at__gte=since)),
            unfinished=Count("pk", filter=_UNFINISHED & Q(finished_at__gte=since)),
            last_activity=Max("updated_at"),
        )
        .order_by()
    )
    return {row["product_id"]: row for row in rows}


def _month_costs(workspace, products) -> dict:
    month = current_period(workspace).month
    rows = (
        UsageRecord.objects.filter(workspace=workspace, month=month, product__in=products)
        .values("product_id")
        .annotate(total=Sum("cost"))
        .order_by()
    )
    return {row["product_id"]: row["total"] for row in rows}


def _state(state) -> dict:
    return {
        "status": state.status if state else AgentStatus.ACTIVE,
        "paused_at": state.paused_at if state else None,
        "paused_by": state.paused_by.full_name if state and state.paused_by else None,
    }


_NO_RUNS = {"active": 0, "completed": 0, "unfinished": 0, "last_activity": None}


def overview(product) -> dict:
    counts = _run_counts([product]).get(product.pk, _NO_RUNS)
    cost = _month_costs(product.workspace, [product]).get(product.pk, ZERO)
    state = AgentState.objects.select_related("paused_by").filter(product=product).first()
    return {
        "state": _state(state),
        "autonomy": controls.AUTONOMY,
        "current_run": current_run(product),
        "last_activity_at": counts["last_activity"],
        "metrics": {
            "active_runs": _measured(counts["active"], "agent_runs"),
            "waiting_for_approval": _measured(
                waiting_for_approval([product]).get(product.pk, 0), "approvals"
            ),
            "completed_7d": _measured(counts["completed"], "agent_runs"),
            "failed_or_partial_7d": _measured(counts["unfinished"], "agent_runs"),
            "ai_cost_month": _measured(f"{cost:.6f}", "usage_records"),
        },
    }


def activity(membership) -> list[dict]:
    """One row per product the member may see (screen 179)."""
    products = list(accessible_products(membership).order_by("name", "pk"))
    counts = _run_counts(products)
    costs = _month_costs(membership.workspace, products)
    waiting = waiting_for_approval(products)
    states = {
        state.product_id: state
        for state in AgentState.objects.select_related("paused_by").filter(product__in=products)
    }
    current = {}
    active = _agent_runs().filter(product__in=products, status__in=ACTIVE_STATUSES)
    for run in active.order_by("status"):  # a running one replaces a queued one
        current[run.product_id] = run
    results = []
    for product in products:
        row = counts.get(product.pk, _NO_RUNS)
        results.append(
            {
                "product_id": product.pk,
                "name": product.name,
                "product_status": product.status,
                "state": _state(states.get(product.pk)),
                "current_run": current.get(product.pk),
                "pending_approvals": _measured(waiting.get(product.pk, 0), "approvals"),
                "failed_or_partial_7d": _measured(row["unfinished"], "agent_runs"),
                "ai_cost_month": _measured(f"{costs.get(product.pk, ZERO):.6f}", "usage_records"),
                "last_activity_at": row["last_activity"],
            }
        )
    return results


def preferences(product) -> dict:
    state = lifecycle.state_of(product)
    return {
        "content_language": state.content_language,
        "effective_content_language": content_language(product.workspace, state.content_language),
        "planning_day": state.planning_day,
        "planning_time": state.planning_time,
        "report_day": state.report_day,
        "report_time": state.report_time,
        "auto_weekly_report": state.auto_weekly_report,
        "auto_content_drafts": state.auto_content_drafts,
        "auto_weekly_plan": state.auto_weekly_plan,
        "automation": automation.recent(product),
        "notify_recommendations": state.notify_recommendations,
    }
