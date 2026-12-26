from django.http import Http404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.audit.models import Action
from apps.audit.services import record
from apps.core.errors import APIError
from apps.products.locking import product_write
from apps.reports.models import KPI, Goal, KpiEntry, Objective
from apps.tasks import times

MAX_GOALS = 20
MAX_ENTRIES = 1000  # of one goal, replaced and removed ones included


def _audit(product, goal, verb, *, user, ip):
    record(
        product.workspace,
        Action.GOAL_CHANGED,
        actor=user,
        ip=ip,
        target=goal,
        target_label=goal.objective_text or goal.get_objective_display(),
        summary=f"{verb} a marketing goal of {product.name}",
        metadata={"change": verb.split()[0].lower()},
        product=product,
    )


def _get(product, goal_id) -> Goal:
    goal = Goal.objects.filter(pk=goal_id, product=product).first()
    if goal is None:
        raise Http404
    return goal


def _check(goal):
    """The free text belongs to "other" and "manual" only, and they need it."""
    errors = {}
    for field, needed in (
        ("objective_text", goal.objective == Objective.OTHER),
        ("kpi_label", goal.kpi == KPI.MANUAL),
    ):
        if not needed:
            setattr(goal, field, "")
        elif not getattr(goal, field):
            errors[field] = ["This field is required."]
    if errors:
        raise ValidationError(errors)


def _save(product, goal):
    _check(goal)
    if goal.is_primary:
        # Demote first: the database allows only one primary goal at any moment.
        Goal.objects.filter(product=product, is_primary=True).exclude(pk=goal.pk).update(
            is_primary=False
        )
    goal.save()


def create_goal(user, product_id, *, ip, is_primary=None, **fields) -> Goal:
    with product_write(user, product_id, "content.edit") as product:
        count = Goal.objects.filter(product=product).count()
        if count >= MAX_GOALS:
            raise APIError(
                "goal_limit_reached",
                f"A product can have at most {MAX_GOALS} goals.",
                status.HTTP_409_CONFLICT,
            )
        goal = Goal(product=product, **fields)
        goal.is_primary = count == 0 if is_primary is None else is_primary
        _save(product, goal)
        _audit(product, goal, "Added", user=user, ip=ip)
    return goal


def update_goal(user, product_id, goal_id, *, ip, **fields) -> Goal:
    with product_write(user, product_id, "content.edit") as product:
        goal = _get(product, goal_id)
        before = {name: getattr(goal, name) for name in fields}
        for name, value in fields.items():
            setattr(goal, name, value)
        _save(product, goal)
        if any(getattr(goal, name) != value for name, value in before.items()):
            _audit(product, goal, "Changed", user=user, ip=ip)
    return goal


def delete_goal(user, product_id, goal_id, *, ip):
    with product_write(user, product_id, "content.edit") as product:
        goal = _get(product, goal_id)
        _audit(product, goal, "Removed", user=user, ip=ip)
        goal.delete()


def _manual_goal(product, goal_id) -> Goal:
    goal = _get(product, goal_id)
    if goal.kpi != KPI.MANUAL:
        raise APIError(
            "goal_not_manual",
            "Mavio measures this goal; numbers are not entered for it.",
            status.HTTP_409_CONFLICT,
        )
    return goal


def _entry(goal, entry_id) -> KpiEntry:
    entry = KpiEntry.objects.filter(pk=entry_id, goal=goal).first()
    if entry is None:
        raise Http404
    if entry.replaced_at or entry.removed_at:
        raise APIError(
            "entry_closed",
            "This entry was corrected or removed already.",
            status.HTTP_409_CONFLICT,
        )
    return entry


def _check_entry(product, goal, day):
    if day > times.today(product):
        raise ValidationError({"day": ["A number of a day that has not come."]})
    if goal.entries.count() >= MAX_ENTRIES:
        raise APIError(
            "entry_limit_reached", "This goal has too many entries.", status.HTTP_409_CONFLICT
        )


def add_entry(user, product_id, goal_id, *, ip, value, day, note="") -> KpiEntry:
    with product_write(user, product_id, "content.edit") as product:
        goal = _manual_goal(product, goal_id)
        _check_entry(product, goal, day)
        entry = KpiEntry.objects.create(
            goal=goal, value=value, day=day, note=note, recorded_by_name=user.full_name
        )
        _audit(product, goal, "Entered a number for", user=user, ip=ip)
    return entry


def correct_entry(user, product_id, goal_id, entry_id, *, ip, **changes) -> KpiEntry:
    """A new entry in place of the old one, which stays as it was."""
    with product_write(user, product_id, "content.edit") as product:
        goal = _manual_goal(product, goal_id)
        old = _entry(goal, entry_id)
        values = {name: getattr(old, name) for name in ("value", "day", "note")} | changes
        _check_entry(product, goal, values["day"])
        KpiEntry.objects.filter(pk=old.pk).update(replaced_at=timezone.now())
        entry = KpiEntry.objects.create(
            goal=goal, corrects=old, recorded_by_name=user.full_name, **values
        )
        _audit(product, goal, "Corrected a number of", user=user, ip=ip)
    return entry


def remove_entry(user, product_id, goal_id, entry_id, *, ip) -> None:
    with product_write(user, product_id, "content.edit") as product:
        goal = _manual_goal(product, goal_id)
        entry = _entry(goal, entry_id)
        KpiEntry.objects.filter(pk=entry.pk).update(
            removed_at=timezone.now(), removed_by_name=user.full_name
        )
        _audit(product, goal, "Removed a number of", user=user, ip=ip)
