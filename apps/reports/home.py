"""What the two home screens show. Every number is the one its own module gives: nothing is
counted a second way here. The number of queries does not grow with products or rows.
"""

from django.db.models import OuterRef, Subquery
from django.utils import timezone

from apps.agent import selectors as agent
from apps.agent.models import AgentRun
from apps.content.models import ContentVersion
from apps.integrations import selectors as integrations
from apps.products import selectors as products_
from apps.products.models import ProductStatus
from apps.publishing.models import Publication
from apps.publishing.models import PublicationStatus as Sent
from apps.reports import figures, goals, periods
from apps.reports.models import Goal
from apps.strategy import selectors as strategy
from apps.strategy.models import APPROVED_PLANS, WeeklyPlan
from apps.tasks import times
from apps.tasks.models import Task, TaskStatus
from apps.usage import selectors as usage

ITEMS = 10  # of what waits for a person
NEXT = 5
TASKS_SHOWN = 10
PRODUCTS_SHOWN = 50

# What waits, the most pressing first: kind -> the status of a publication or a task.
_SENDING = {
    "publication_uncertain": Sent.UNCERTAIN,
    "publication_failed": Sent.FAILED,
    "publication_blocked": Sent.BLOCKED,
    "publication_overdue": Sent.OVERDUE,
}
_STUCK = {"task_failed": TaskStatus.FAILED, "task_blocked": TaskStatus.BLOCKED}


def _item(kind, product_id, key, label, at, reason=None) -> dict:
    return {
        "kind": kind,
        "product_id": product_id,
        "id": key,
        "label": label,
        "at": at,
        "reason": reason,
    }


def _title():
    current = ContentVersion.objects.filter(
        content=OuterRef("pk"), number=OuterRef("current_version")
    )
    return Subquery(current.values("title")[:1])


def attention(products) -> dict:
    """{total, counts by kind, items} over these products, at most ITEMS items. The approvals
    are those the agent's screens count."""
    approvals = agent.approval_queries()
    waiting = {kind: query.filter(product__in=products) for kind, query in approvals.items()}
    sendings = Publication.objects.filter(product__in=products)
    tasks = Task.objects.filter(product__in=products)
    broken = [p for p in products if integrations.is_broken(p)]

    counts, items = {}, []

    def take(kind, queryset, make):
        counts[kind] = queryset.count()
        room = ITEMS - len(items)
        if counts[kind] and room > 0:
            items.extend(make(row) for row in queryset[:room])

    for kind, sent in _SENDING.items():
        take(
            kind,
            sendings.filter(status=sent)
            .select_related("content", "version")
            .order_by("scheduled_at", "pk"),
            lambda row, kind=kind: _item(
                kind,
                row.product_id,
                row.pk,
                f"CNT-{row.content.number} {row.version.title}",
                row.scheduled_at,
                row.failure_code or None,
            ),
        )
    counts["telegram_broken"] = len(broken)
    for product in broken[: max(ITEMS - len(items), 0)]:
        found = product.telegram
        items.append(
            _item(
                "telegram_broken",
                product.pk,
                product.pk,
                found.channel_title or "Telegram",
                found.checked_at,
                found.failure_code or found.status,
            )
        )
    take(
        "content_approval",
        waiting["content_approval"].annotate(title=_title()).order_by("updated_at", "pk"),
        lambda row: _item(
            "content_approval",
            row.product_id,
            row.pk,
            f"CNT-{row.number} {row.title}",
            row.updated_at,
        ),
    )
    take(
        "strategy_approval",
        waiting["strategy_approval"].order_by("updated_at", "pk"),
        lambda row: _item(
            "strategy_approval", row.product_id, row.pk, f"v{row.number}", row.updated_at
        ),
    )
    take(
        "plan_approval",
        waiting["plan_approval"].order_by("week_start", "pk"),
        lambda row: _item(
            "plan_approval", row.product_id, row.pk, f"Week {row.week_number}", row.updated_at
        ),
    )

    def task(kind, row, reason=None):
        label = f"TSK-{row.number} {row.title}"
        return _item(kind, row.product_id, row.pk, label, row.updated_at, reason)

    take(
        "task_approval",
        waiting["task_approval"].order_by("scheduled_at", "number", "pk"),
        lambda row: task("task_approval", row),
    )
    for kind, state in _STUCK.items():
        take(
            kind,
            tasks.filter(status=state).order_by("number", "pk"),
            lambda row, kind=kind: task(kind, row, row.result_note or None),
        )
    return {"total": sum(counts.values()), "counts": counts, "items": items}


def _post(row) -> dict:
    return {
        "id": row.pk,
        "content_id": row.content_id,
        "number": f"CNT-{row.content.number}",
        "title": row.version.title,
        "status": row.status,
        "scheduled_at": row.scheduled_at,
        "published_at": row.published_at,
    }


def _posts(product, status, order) -> list:
    found = Publication.objects.filter(product=product, status=status)
    return [_post(row) for row in found.select_related("content", "version").order_by(order)[:NEXT]]


def _runs(products) -> list:
    found = AgentRun.objects.filter(product__in=products).exclude(operation=agent.CHAT_TURN)
    fields = ["id", "product_id", "operation", "title", "status", "error_code"]
    return list(
        found.order_by("-created_at", "pk").values(*fields, "created_at", "finished_at")[:NEXT]
    )


def _setup(*, product, intelligence, telegram, first_plan) -> list:
    steps = {
        "product": product,
        "intelligence": intelligence,
        "telegram": telegram,
        "first_plan": first_plan,
    }
    return [{"step": step, "done": bool(done)} for step, done in steps.items()]


def _week_plan(product) -> dict | None:
    week = times.monday(times.today(product))
    plan = strategy.plans(product).filter(week_start=week, status__in=APPROVED_PLANS).first()
    if plan is None:
        return None
    tasks = Task.objects.filter(plan=plan).exclude(status=TaskStatus.CANCELLED)
    fields = ["id", "number", "title", "status", "type", "assignee_type", "scheduled_at"]
    shown = [
        {**row, "number": f"TSK-{row['number']}"}
        for row in tasks.order_by("scheduled_at", "number").values(*fields)[:TASKS_SHOWN]
    ]
    return {
        "id": plan.pk,
        "week_number": plan.week_number,
        "week_start": plan.week_start,
        "status": plan.status,
        "tasks_total": plan.tasks_total,
        "tasks_completed": plan.tasks_completed,
        "tasks": shown,
    }


def _goal_fields(goal) -> dict:
    return {
        "id": goal.pk,
        "objective": goal.objective,
        "objective_text": goal.objective_text,
        "kpi": goal.kpi,
        "kpi_label": goal.kpi_label,
        "target": goal.target,
    }


def _goal(product) -> dict | None:
    goal = Goal.objects.filter(product=product).order_by("-is_primary", "created_at").first()
    if goal is None:
        return None
    return {**_goal_fields(goal), "progress": goals.progress(product, [goal])[goal.pk]}


def product_home(product) -> dict:
    """`product` has the member's `membership`."""
    active = product.status == ProductStatus.ACTIVE
    product = integrations.with_telegram(type(product).objects.filter(pk=product.pk))[0]
    steps = {item["step"]: item for item in products_.onboarding_steps(product)}
    finished = product.onboarding.completed_at is not None
    telegram = integrations.telegram_state(product)
    planned = WeeklyPlan.objects.filter(product=product, status__in=APPROVED_PLANS).exists()
    return {
        "as_of": timezone.now(),
        "product": {
            "id": product.pk,
            "name": product.name,
            "status": product.status,
            "onboarding_completed": finished,
            "missing": steps[7]["missing"],
        },
        "setup": _setup(
            product=True,
            intelligence=finished,
            telegram=telegram["connected"],
            first_plan=planned,
        ),
        "agent": agent.overview(product),
        "telegram": telegram,
        "attention": attention([product] if active else []),
        "plan": _week_plan(product),
        "goal": _goal(product),
        "results": figures.overview(product, periods.chosen(product), compared=True),
        "upcoming": _posts(product, Sent.SCHEDULED, "scheduled_at"),
        "recent_posts": _posts(product, Sent.PUBLISHED, "-published_at"),
        "recent_runs": _runs([product]),
    }


def workspace_home(membership) -> dict:
    visible = integrations.with_telegram(
        products_.products(membership).order_by("status", "name", "pk")
    )
    active = [p for p in visible if p.status == ProductStatus.ACTIVE]
    shown = visible[:PRODUCTS_SHOWN]
    activity = {row["product_id"]: row for row in agent.activity(membership)}
    results = {row["product_id"]: row for row in figures.workspace(shown)} if shown else {}
    primary = {}
    for goal in Goal.objects.filter(product__in=shown).order_by("-is_primary", "created_at"):
        primary.setdefault(goal.product_id, goal)
    connected = [integrations.telegram_state(p)["connected"] for p in visible]
    planned = WeeklyPlan.objects.filter(product__in=visible, status__in=APPROVED_PLANS).exists()
    spent = usage.overview(membership)
    rows = []
    for product in shown:
        row, numbers = activity[product.pk], results[str(product.pk)]
        rows.append(
            {
                "product_id": product.pk,
                "name": product.name,
                "domain": product.domain,
                "status": product.status,
                "onboarding_completed": product.onboarding.completed_at is not None,
                "state": row["state"],
                "current_run": row["current_run"],
                "last_activity_at": row["last_activity_at"],
                "pending_approvals": row["pending_approvals"],
                "telegram_status": integrations.telegram_state(product)["status"],
                "goal": _goal_fields(goal) if (goal := primary.get(product.pk)) else None,
                "results": {
                    name: numbers[name]
                    for name in (
                        "published_posts",
                        "tracked_clicks",
                        "planned_tasks",
                        "completed_tasks",
                    )
                },
                "execution_problems": numbers["execution_problems"],
            }
        )
    waiting = attention(active)
    return {
        "as_of": timezone.now(),
        "setup": _setup(
            product=visible,
            intelligence=any(p.onboarding.completed_at for p in visible),
            telegram=any(connected),
            first_plan=planned,
        ),
        "totals": {
            "products": len(visible),
            "active": len(active),
            "archived": len(visible) - len(active),
            "agents_paused": sum(activity[p.pk]["state"]["status"] == "paused" for p in active),
            "agents_working": sum(activity[p.pk]["current_run"] is not None for p in active),
            "pending_approvals": sum(activity[p.pk]["pending_approvals"]["value"] for p in active),
        },
        "usage": {
            name: spent[name]
            for name in ("month", "currency", "scope", "cost", "limit", "remaining")
        },
        "products": rows,
        "more_products": len(visible) > len(shown),
        "attention": waiting,
        "recent_runs": _runs(visible),
    }
