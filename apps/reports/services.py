from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.audit.models import Action
from apps.audit.services import record
from apps.core.errors import APIError
from apps.products.locking import product_write
from apps.reports.models import KPI, Goal, Objective

MAX_GOALS = 20


def _audit(product, goal, verb, *, user, ip):
    record(
        product.workspace,
        Action.GOAL_CHANGED,
        actor=user,
        ip=ip,
        target=goal,
        target_label=goal.objective_text or goal.get_objective_display(),
        summary=f"{verb} a marketing goal of {product.name}",
        metadata={"change": verb.lower()},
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
