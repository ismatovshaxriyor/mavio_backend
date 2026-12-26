"""Plan approvals and dependencies racing each other on real PostgreSQL."""

from contextlib import contextmanager
from uuid import UUID

import pytest
from django.db import transaction

from apps.audit.models import AuditEvent
from apps.strategy import plan_content, plans
from apps.strategy.models import WeeklyPlan
from apps.tasks import services as tasks
from apps.tasks.models import Task, TaskDependency
from apps.workspaces.access import get_product_or_404
from tests.plan_helpers import content, manual_plan, new_task
from tests.strategy_helpers import approve, day, get_version, ready_world
from tests.test_agent_concurrency import hold, race
from tests.test_strategy_versions import written

pytestmark = pytest.mark.django_db(transaction=True)


@contextmanager
def unlocked(user, product_id, permission, **kwargs):
    with transaction.atomic():
        product = get_product_or_404(user, product_id)
        # What `product_write` would have set.
        product.membership = product.workspace.memberships.get(user=user)
        yield product


@pytest.fixture
def world():
    owner, client, product = ready_world()
    draft = written(client, product)
    assert approve(client, product, draft).status_code == 200
    assert get_version(client, product, draft["id"])["status"] == "active"
    return owner, client, product


def approval(owner, product, plan):
    def call():
        return plans.approve(
            owner,
            product.pk,
            plan["id"],
            ip=None,
            number=plan["number"],
            content_hash=plan["content_hash"],
        ).status

    return call


def two_plans(client, product):
    return [manual_plan(client, product), manual_plan(client, product)]


@pytest.mark.parametrize("locked", [True, False])
def test_one_approved_plan_per_week_at_once(world, monkeypatch, locked):
    owner, client, product = world
    both = two_plans(client, product)
    if not locked:
        monkeypatch.setattr(plans, "product_write", unlocked)
    hold(monkeypatch, plans, "_check_approvable")
    results = race(*[approval(owner, product, plan) for plan in both])
    assert sorted(results) == ["active", "week_already_planned"]
    assert WeeklyPlan.objects.filter(status="active").count() == 1
    assert Task.objects.count() == 1
    assert AuditEvent.objects.filter(action="weekly_plan.approved").count() == 1


def test_the_same_approval_twice_at_once_creates_the_tasks_once(world, monkeypatch):
    owner, client, product = world
    plan = manual_plan(client, product)
    hold(monkeypatch, plans, "_check_approvable")
    assert race(*[approval(owner, product, plan)] * 2) == ["active", "active"]
    assert Task.objects.count() == 1
    assert AuditEvent.objects.filter(action="weekly_plan.approved").count() == 1


def test_an_edit_and_an_approval_never_both_happen(world, monkeypatch):
    owner, client, product = world
    plan = manual_plan(client, product)
    hold(monkeypatch, plan_content, "content_hash")

    def edit():
        value = content(("b", "research", day(1), {}))
        plans.edit(owner, product.pk, plan["id"], revision=plan["revision"], content=value)
        return "edited"

    results = race(approval(owner, product, plan), edit)
    assert sorted(results) in (["active", "plan_not_editable"], ["edited", "version_conflict"])
    stored = WeeklyPlan.objects.get()
    if stored.status == "active":
        assert stored.approved_hash == plan["content_hash"]
        assert stored.approved_hash == plan_content.content_hash(
            stored.number, stored.week_start, stored.strategy_version_id, stored.content
        )


def test_two_dependencies_at_once_form_no_circle(world, monkeypatch):
    owner, client, product = world
    first, second = new_task(client, product), new_task(client, product)
    hold(monkeypatch, tasks, "_write_dependencies")

    def link(task, needed):
        def call():
            tasks.edit(
                owner,
                product.pk,
                task["id"],
                version=task["version"],
                depends_on=[UUID(needed["id"])],
            )
            return "linked"

        return call

    results = race(link(first, second), link(second, first))
    assert sorted(results) == ["dependency_cycle", "linked"]
    assert TaskDependency.objects.count() == 1
