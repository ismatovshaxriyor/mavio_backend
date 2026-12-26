"""What people do with weekly plans. Approval is only here."""

from datetime import date, timedelta

from django.db import IntegrityError
from django.http import Http404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import Throttled, ValidationError

from apps.agent import services as agent
from apps.agent.models import Trigger
from apps.audit.models import Action
from apps.audit.services import record
from apps.core.choices import content_language
from apps.core.errors import APIError
from apps.products.locking import product_write
from apps.strategy import plan_content, plan_drafts, selectors
from apps.strategy.models import Author, PlanBrief, PlanStatus, WeeklyPlan
from apps.tasks import services as tasks
from apps.tasks import times
from apps.usage import services as usage


def _conflict(code, message, details=None):
    return APIError(code, message, status.HTTP_409_CONFLICT, details)


def _get(product, plan_id) -> WeeklyPlan:
    plan = WeeklyPlan.objects.select_related("strategy_version").filter(pk=plan_id, product=product)
    if not (plan := plan.first()):
        raise Http404
    return plan


def _check_draft(plan):
    if plan.status != PlanStatus.DRAFT:
        raise _conflict("plan_not_editable", "Only a draft plan can be changed.")


def _strategy(product):
    version = selectors.active_version(product)
    if version is None:
        raise _conflict("strategy_not_active", "Approve a strategy first.")
    return version


def week_of(product, version, requested: date | None) -> date:
    """The Monday of the week to plan. By default the first week of the strategy, from this or
    the next Monday on, that has no approved plan."""
    today = times.today(product)
    period = version.content["period"]
    starts, ends = date.fromisoformat(period["starts_on"]), date.fromisoformat(period["ends_on"])
    if requested is not None:
        if requested.weekday() != 0:
            raise ValidationError({"week_start": ["A week starts on a Monday."]})
        if requested + timedelta(days=6) < today:
            raise ValidationError({"week_start": ["This week is over."]})
        if requested > ends or requested + timedelta(days=6) < starts:
            raise ValidationError({"week_start": ["Outside the period of the strategy."]})
        return requested
    week = max(times.monday(today + timedelta(days=6)), times.monday(starts))
    taken = set(
        WeeklyPlan.objects.filter(
            product=product, status__in=("active", "paused"), week_start__gte=week
        ).values_list("week_start", flat=True)
    )
    while week in taken:
        week += timedelta(days=7)
    if week > ends:
        raise _conflict("strategy_period_over", "The strategy has no week left to plan.")
    return week


def generate(user, product_id, config):
    """Start a generation. The draft appears while it runs."""
    with product_write(user, product_id, "content.edit") as product:
        config = dict(config)
        version = _strategy(product)
        week = week_of(product, version, config.pop("week_start", None))
        config["language"] = content_language(product.workspace, config.get("language"))
        brief = PlanBrief.objects.create(
            product=product,
            strategy_version=version,
            week_start=week,
            config=config,
            requested_by_name=user.full_name,
        )
        run = agent.start(
            user,
            product_id,
            selectors.GENERATE_PLAN,
            input={"brief_id": str(brief.pk)},
            trigger=Trigger.MANUAL,
        )
        PlanBrief.objects.filter(pk=brief.pk).update(run_id=run.pk)
    return run


FIRST_WEEK = {"activity": "standard", "focus": "", "instructions": ""}


def _not_started(code, message) -> dict:
    return {"run_id": None, "error": {"code": code, "message": message}}


def generate_first_week(user, product_id) -> dict:
    """After a strategy was approved. The approval stands whatever happens here: the reason why
    no generation started is returned instead of raised. Unexpected errors are raised."""
    try:
        with product_write(user, product_id, "content.edit") as product:
            usage.ensure_available(product)
        run = generate(user, product_id, dict(FIRST_WEEK))
    except Http404:
        # Deleted, or the user's access was withdrawn, since the approval.
        return _not_started("not_found", "Not found.")
    except Throttled as error:
        reason = _not_started("throttled", str(error.detail))
        if error.wait is not None:
            reason["error"]["retry_after"] = int(error.wait)
        return reason
    except APIError as error:
        return _not_started(error.code, error.message)
    return {"run_id": str(run.pk), "error": None}


def _checked(product, plan_week, value) -> dict:
    content = plan_content.clean(value)
    if plan_content.outside_week(content, plan_week):
        raise ValidationError({"content": ["Every task date must lie within the week."]})
    for item in content["tasks"]:
        if item["assignee_id"]:
            tasks.check_assignee(product, item["assignee_id"])
    return content


def create_manual(user, product_id, *, week_start=None, content=None) -> WeeklyPlan:
    with product_write(user, product_id, "content.edit") as product:
        version = _strategy(product)
        week = week_of(product, version, week_start)
        language = content_language(product.workspace)
        value = content or plan_drafts.skeleton(version, week, language)
        return plan_drafts.create(
            product,
            version,
            week,
            _checked(product, week, value),
            author=Author.PERSON,
            created_by_name=user.full_name,
            edited_at=timezone.now(),
        )


def edit(user, product_id, plan_id, *, revision, content) -> WeeklyPlan:
    with product_write(user, product_id, "content.edit") as product:
        plan = _get(product, plan_id)
        _check_draft(plan)
        if plan.revision != revision:
            raise _conflict(
                "version_conflict",
                "The plan was changed meanwhile. Load it again.",
                {"revision": plan.revision},
            )
        plan_drafts.write(plan, _checked(product, plan.week_start, content), by_person=True)
    return plan


def _check_approvable(product, plan, number, content_hash):
    expected = plan_content.content_hash(
        plan.number, plan.week_start, plan.strategy_version_id, plan.content
    )
    if number != plan.number or content_hash != expected:
        raise _conflict(
            "version_conflict",
            "The plan was changed meanwhile. Load it again.",
            {"revision": plan.revision},
        )
    if not plan.complete:
        raise _conflict("plan_incomplete", "A plan without tasks cannot be approved.")
    if plan.week_start + timedelta(days=6) < times.today(product):
        raise _conflict("plan_week_passed", "This week is over.")
    today, now = times.today(product), timezone.now()
    past = [
        item["key"]
        for item in plan.content["tasks"]
        if date.fromisoformat(item["date"]) < today
        or (
            item["time"]
            and times.to_utc(product, date.fromisoformat(item["date"]), times.clock(item["time"]))
            <= now
        )
    ]
    if past:
        raise _conflict(
            "plan_times_passed",
            "Some tasks are dated in the past. Change them first.",
            {"tasks": past},
        )
    _checked(product, plan.week_start, plan.content)


def approve(user, product_id, plan_id, *, ip, number, content_hash) -> WeeklyPlan:
    """Activate exactly what the person saw, and create its tasks."""
    try:
        with product_write(user, product_id, "strategy.approve") as product:
            plan = _get(product, plan_id)
            if plan.status in ("active", "paused") and plan.approved_hash == content_hash:
                return plan
            _check_draft(plan)
            _check_approvable(product, plan, number, content_hash)
            plan.status = PlanStatus.ACTIVE
            plan.approved_at, plan.approved_by = timezone.now(), user
            plan.approved_by_name, plan.approved_hash = user.full_name, content_hash
            plan.save(
                update_fields=[
                    "status",
                    "approved_at",
                    "approved_by",
                    "approved_by_name",
                    "approved_hash",
                    "updated_at",
                ]
            )
            created = tasks.create_from_plan(product, plan, user=user)
            _audit(
                product,
                plan,
                Action.PLAN_APPROVED,
                f"Approved the plan of week {plan.week_number} of {product.name}",
                user=user,
                ip=ip,
                metadata={"number": number, "content_hash": content_hash, "tasks": created},
            )
    except IntegrityError as error:
        # The database allows one approved plan per product and week.
        if "plan_one_approved_per_week" not in str(error):
            raise
        raise _conflict("week_already_planned", "This week already has an approved plan.") from None
    return plan


def reject(user, product_id, plan_id, *, ip, reason="") -> WeeklyPlan:
    with product_write(user, product_id, "strategy.approve") as product:
        plan = _get(product, plan_id)
        if plan.status == PlanStatus.REJECTED:
            return plan
        _check_draft(plan)
        plan.status, plan.rejected_at = PlanStatus.REJECTED, timezone.now()
        plan.rejected_by_name, plan.rejection_reason = user.full_name, reason
        plan.save(
            update_fields=[
                "status",
                "rejected_at",
                "rejected_by_name",
                "rejection_reason",
                "updated_at",
            ]
        )
        _audit(
            product,
            plan,
            Action.PLAN_REJECTED,
            f"Rejected the plan of week {plan.week_number} of {product.name}",
            user=user,
            ip=ip,
        )
    return plan


def _switch(user, product_id, plan_id, *, ip, source, target, action, verb) -> WeeklyPlan:
    with product_write(user, product_id, "strategy.approve") as product:
        plan = _get(product, plan_id)
        if plan.status == target:
            return plan
        if plan.status != source:
            raise _conflict("plan_not_approved", "Only an approved plan can be paused or resumed.")
        plan.status = target
        plan.paused_at = timezone.now() if target == PlanStatus.PAUSED else None
        plan.save(update_fields=["status", "paused_at", "updated_at"])
        _audit(
            product,
            plan,
            action,
            f"{verb} the plan of week {plan.week_number} of {product.name}",
            user=user,
            ip=ip,
        )
    return plan


def pause(user, product_id, plan_id, *, ip) -> WeeklyPlan:
    return _switch(
        user,
        product_id,
        plan_id,
        ip=ip,
        source=PlanStatus.ACTIVE,
        target=PlanStatus.PAUSED,
        action=Action.PLAN_PAUSED,
        verb="Paused",
    )


def resume(user, product_id, plan_id, *, ip) -> WeeklyPlan:
    return _switch(
        user,
        product_id,
        plan_id,
        ip=ip,
        source=PlanStatus.PAUSED,
        target=PlanStatus.ACTIVE,
        action=Action.PLAN_RESUMED,
        verb="Resumed",
    )


def _audit(product, plan, action, summary, *, user, ip, metadata=None):
    record(
        product.workspace,
        action,
        actor=user,
        ip=ip,
        target=plan,
        target_label=f"week {plan.week_number}",
        summary=summary,
        metadata=metadata,
        product=product,
    )
