"""Writing weekly plan drafts. Everything a pipeline may do with plans is here: nothing in this
module approves a plan or changes an approved one.

Call every function while the product row is locked.
"""

from datetime import date, timedelta

from django.db.models import Max
from django.utils import timezone

from apps.notifications.models import Category
from apps.notifications.services import notify
from apps.strategy import phrases, plan_content
from apps.strategy.models import Author, PlanStatus, WeeklyPlan

MAVIO = "Mavio"


def first_week(version) -> date:
    """The Monday of week 1: the week the strategy starts in, or the next one if it starts in
    that week's second half (Friday or later)."""
    start = date.fromisoformat(version.content["period"]["starts_on"])
    monday = start - timedelta(days=start.weekday())
    return monday + timedelta(days=7) if start.weekday() >= 4 else monday


def week_number(version, week_start) -> int:
    return max(1, (week_start - first_week(version)).days // 7 + 1)


def skeleton(version, week_start, language) -> dict:
    """A plan before anything is proposed: the week and the primary objective."""
    items = (version.content.get("objectives") or {}).get("items") or []
    primary = next((item["name"] for item in items if item["primary"]), "")
    title = phrases.text(language, "plan_title", number=week_number(version, week_start))
    return plan_content.clean({"title": title, "objective": primary})


def create(product, version, week_start, content, **fields) -> WeeklyPlan:
    last = WeeklyPlan.objects.filter(product=product).aggregate(number=Max("number"))["number"]
    return WeeklyPlan.objects.create(
        product=product,
        strategy_version=version,
        number=(last or 0) + 1,
        week_start=week_start,
        week_number=week_number(version, week_start),
        content=content,
        complete=bool(content["tasks"]),
        **fields,
    )


def write(plan, content, *, by_person) -> None:
    if plan.status != PlanStatus.DRAFT:
        raise ValueError("Only a draft can be written.")
    plan.content, plan.complete = content, bool(content["tasks"])
    plan.revision += 1
    if by_person:
        plan.edited_at = timezone.now()
    plan.save(update_fields=["content", "complete", "revision", "edited_at", "updated_at"])


def start_generated(product, brief, content) -> WeeklyPlan:
    plan = create(
        product,
        brief.strategy_version,
        brief.week_start,
        content,
        author=Author.MAVIO,
        created_by_name=MAVIO,
        run_id=brief.run_id,
        config=brief.config,
    )
    brief.plan, brief.draft_revision = plan, plan.revision
    brief.save(update_fields=["plan", "draft_revision", "updated_at"])
    return plan


def fill(product, brief, content) -> WeeklyPlan:
    """A draft that a person changed meanwhile is left as it is; the proposal gets its own."""
    plan = WeeklyPlan.objects.get(pk=brief.plan_id)
    if plan.status == PlanStatus.DRAFT and plan.revision == brief.draft_revision:
        write(plan, content, by_person=False)
        brief.draft_revision = plan.revision
        brief.save(update_fields=["draft_revision", "updated_at"])
        return plan
    return start_generated(product, brief, content)


def archive_replaced(product, keep, *, before) -> None:
    """Older generated drafts of the same week that no person ever touched."""
    WeeklyPlan.objects.filter(
        product=product,
        week_start=keep.week_start,
        status=PlanStatus.DRAFT,
        author=Author.MAVIO,
        edited_at=None,
        created_at__lt=before,
    ).exclude(pk=keep.pk).update(status=PlanStatus.ARCHIVED, updated_at=timezone.now())


def notify_ready(product, plan, *, exclude_user) -> None:
    if not plan.complete or plan.status != PlanStatus.DRAFT:
        return
    notify(
        product.workspace,
        Category.APPROVAL,
        f"Weekly plan for week {plan.week_number} is ready for review",
        f"A weekly plan of {product.name} is waiting for approval.",
        permission="strategy.approve",
        product=product,
        exclude_user=exclude_user,
        target_type="weekly_plan",
        target_id=plan.pk,
        dedupe_key=f"plan-ready:{plan.pk}",
    )
