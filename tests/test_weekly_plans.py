from datetime import UTC, datetime

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.agent import controls
from apps.agent.services import PRODUCT_STARTS_PER_HOUR
from apps.ai.models import ModelRoute
from apps.audit.models import AuditEvent
from apps.core import ratelimit
from apps.products.models import Product
from apps.strategy import plans
from apps.strategy.models import PlanBrief, PlanStatus, StrategyVersion, WeeklyPlan
from apps.tasks import times
from apps.tasks.models import Task, TaskDependency
from apps.workspaces.models import Membership
from tests.agent_helpers import WIRE, answer, retry, url
from tests.helpers import add_member, assert_error, client_for
from tests.plan_helpers import (
    WEEK,
    act,
    approve_plan,
    content,
    generate_week,
    get_plan,
    manual_plan,
    new_task,
    proposed_plan,
    strategy_world,
    week_plan,
)
from tests.strategy_helpers import (
    approve,
    day,
    drafted,
    get_version,
    put_section,
    ready_world,
    theme,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def world(provider, deliver):
    return strategy_world(provider, deliver)


def spend_everything(client, product):
    response = client.put(
        f"/api/v1/workspaces/{product.workspace_id}/budget",
        {"monthly_limit": "0", "product_limits": []},
        format="json",
    )
    assert response.status_code == 200, response.content


def freeze(monkeypatch, at):
    monkeypatch.setattr(timezone, "now", lambda: at)


# Generation


def test_a_generated_plan_is_a_draft_of_the_active_strategy(world, provider, deliver):
    _, client, product, version = world
    plan = proposed_plan(client, product, provider, deliver)
    assert plan["status"] == "draft" and plan["state"] == "waiting_for_approval"
    assert (plan["week_start"], plan["week_end"], plan["week_number"]) == (
        WEEK,
        day(6),
        1,
    )
    assert plan["strategy_version"] == {"id": version["id"], "number": version["number"]}
    assert plan["title"] == "Week 1" and plan["author"] == "mavio"
    tasks = plan["content"]["tasks"]
    assert [t["depends_on"] for t in tasks] == [[], ["t1"], ["t2"]]
    assert tasks[2] | {"channel": "telegram", "assignee_type": "mavio", "time": "10:00"} == tasks[2]
    assert not Task.objects.exists(), "tasks exist only after approval"


def test_a_failed_proposal_keeps_the_prepared_week(world, provider, deliver):
    _, client, product, _ = world
    provider.queue(WIRE.error(500))
    run = generate_week(client, product, deliver)
    assert run["status"] == "failed" and run["error"]["code"], run
    plan = WeeklyPlan.objects.get()
    assert plan.content["title"] == "Week 1" and plan.content["objective"]
    assert not plan.complete and plan.status == "draft"
    body = get_plan(client, product, plan.pk)
    assert_error(approve_plan(client, product, body), 409, "plan_incomplete")


def test_a_retry_never_overwrites_what_a_person_wrote(world, provider, deliver):
    _, client, product, _ = world
    provider.queue(WIRE.error(500))
    run = generate_week(client, product, deliver)
    plan = get_plan(client, product, WeeklyPlan.objects.get().pk)
    mine = content(("mine", "manual_action", day(0), {}), title="My week")
    response = client.put(
        url(product, f"/weekly-plans/{plan['id']}"),
        {"revision": plan["revision"], "content": mine},
    )
    assert response.status_code == 200, response.content
    provider.queue(answer(week_plan()))
    assert retry(client, run["id"], deliver)["status"] == "completed"
    assert get_plan(client, product, plan["id"])["title"] == "My week"
    assert WeeklyPlan.objects.count() == 2


def test_an_unsupported_title_is_objected_to_once_then_dropped(world, provider, deliver):
    _, client, product, _ = world
    bad = week_plan()
    bad["tasks"][0]["title"] = "Ask 500 teams that trust us"
    provider.queue(answer(bad), answer(bad))
    run = generate_week(client, product, deliver)
    assert run["status"] == "completed" and len(provider.requests) == 2
    tasks = WeeklyPlan.objects.get().content["tasks"]
    assert [t["key"] for t in tasks] == ["t2", "t3"] and tasks[0]["depends_on"] == []


def test_a_cycle_in_the_answer_is_repaired(world, provider, deliver):
    _, client, product, _ = world
    bad = week_plan()
    bad["tasks"][0]["depends_on"] = ["t3"]
    provider.queue(answer(bad), answer(week_plan()))
    assert generate_week(client, product, deliver)["status"] == "completed"
    assert len(provider.requests) == 2


def test_a_newer_generation_replaces_only_an_untouched_draft(world, provider, deliver):
    _, client, product, _ = world
    first = proposed_plan(client, product, provider, deliver)
    second = proposed_plan(client, product, provider, deliver)
    assert get_plan(client, product, first["id"])["status"] == "archived"
    edited = client.put(
        url(product, f"/weekly-plans/{second['id']}"),
        {"revision": second["revision"], "content": second["content"]},
    )
    assert edited.status_code == 200, edited.content
    proposed_plan(client, product, provider, deliver)
    assert get_plan(client, product, second["id"])["status"] == "draft"


def test_generation_needs_a_strategy_an_unpaused_agent_and_budget(provider, deliver):
    _, client, product = ready_world()
    path = url(product, "/weekly-plans/generate")
    assert_error(client.post(path, {}), 409, "strategy_not_active")
    assert_error(client.post(url(product, "/weekly-plans"), {}), 409, "strategy_not_active")
    version = drafted(client, product, provider, deliver)
    approve(client, product, version)
    provider.requests.clear()
    client.post(url(product, "/agent/pause"))
    assert_error(client.post(path, {}), 409, "agent_paused")
    client.post(url(product, "/agent/resume"))
    spend_everything(client, product)
    run = generate_week(client, product, deliver)
    assert run["error"]["code"] == "ai_budget_exceeded", run
    assert not provider.requests
    assert WeeklyPlan.objects.get().content["tasks"] == []


@pytest.mark.parametrize(
    ("week_start", "why"),
    [("2027-01-05", "Monday"), ("2026-12-14", "over"), ("2027-03-01", "period")],
)
def test_the_week_must_fit(world, week_start, why):
    _, client, product, _ = world
    response = client.post(url(product, "/weekly-plans"), {"week_start": week_start})
    error = assert_error(response, 400, "validation_error")
    assert why in error["details"]["week_start"][0]


# People


def test_a_persons_plan_is_edited_with_optimistic_locking(world):
    _, client, product, _ = world
    plan = manual_plan(client, product)
    path = url(product, f"/weekly-plans/{plan['id']}")
    changed = content(("a", "research", day(1), {}), ("b", "research", day(2), {}))
    saved = client.put(path, {"revision": plan["revision"], "content": changed}).json()
    assert saved["revision"] == plan["revision"] + 1 and len(saved["content"]["tasks"]) == 2
    stale = client.put(path, {"revision": plan["revision"], "content": changed})
    assert_error(stale, 409, "version_conflict")
    outside = content(("a", "research", day(7), {}))
    response = client.put(path, {"revision": saved["revision"], "content": outside})
    assert_error(response, 400, "validation_error")
    circle = content(
        ("a", "research", day(1), {"depends_on": ["b"]}),
        ("b", "research", day(2), {"depends_on": ["a"]}),
    )
    response = client.put(path, {"revision": saved["revision"], "content": circle})
    assert_error(response, 400, "validation_error")


def test_approval_covers_exactly_what_was_seen_and_creates_the_tasks(world, provider, deliver):
    _, client, product, _ = world
    plan = proposed_plan(client, product, provider, deliver)
    path = url(product, f"/weekly-plans/{plan['id']}")
    stale = plan | {"content_hash": "0" * 64}
    assert_error(approve_plan(client, product, stale), 409, "version_conflict")
    response = approve_plan(client, product, plan)
    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["status"], body["tasks_total"], body["tasks_completed"]) == ("active", 3, 0)
    assert approve_plan(client, product, plan).status_code == 200
    assert Task.objects.count() == 3, "a repeated approval creates nothing"
    by_key = {t.plan_key: t for t in Task.objects.all()}
    assert [by_key[k].status for k in ("t1", "t2", "t3")] == ["planned", "blocked", "blocked"]
    publish = by_key["t3"]
    assert (
        publish.approved_for
        == publish.scheduled_at
        == times.to_utc(product, publish.scheduled_at.date(), times.clock("10:00"))
    )
    assert publish.requires_approval and by_key["t1"].deadline_at
    event = AuditEvent.objects.get(action="weekly_plan.approved")
    assert event.metadata["content_hash"] == plan["content_hash"]
    assert_error(client.put(path, {"revision": 1, "content": {}}), 409, "plan_not_editable")
    linked = get_version(client, product, plan["strategy_version"]["id"])
    assert linked["linked_weekly_plans"] == 1


def test_the_database_keeps_an_approved_plan_as_it_was(world):
    _, client, product, _ = world
    plan = manual_plan(client, product)
    approve_plan(client, product, plan)
    queryset = WeeklyPlan.objects.filter(pk=plan["id"])
    for change in (
        {"content": content(title="Other")},
        {"status": PlanStatus.DRAFT, "approved_at": None},
        {"approved_hash": "x"},
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            queryset.update(**change)
    with pytest.raises(DatabaseError), transaction.atomic():
        Task.objects.filter(plan_id=plan["id"]).delete()
        queryset.delete()
        with transaction.get_connection().cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_one_approved_plan_per_week(world):
    _, client, product, _ = world
    first, second = manual_plan(client, product), manual_plan(client, product)
    assert approve_plan(client, product, first).status_code == 200
    assert_error(approve_plan(client, product, second), 409, "week_already_planned")
    assert Task.objects.count() == 1
    later = client.post(url(product, "/weekly-plans"), {}).json()
    assert later["week_start"] == day(7), "the next free week"


def test_a_plan_with_past_times_is_not_approved(world, monkeypatch):
    _, client, product, _ = world
    plan = manual_plan(client, product, ("a", "publishing", day(1), {"time": "09:00"}))
    freeze(monkeypatch, datetime(2027, 1, 6, 12, tzinfo=UTC))
    error = assert_error(approve_plan(client, product, plan), 409, "plan_times_passed")
    assert error["details"] == {"tasks": ["a"]}
    freeze(monkeypatch, datetime(2027, 1, 20, tzinfo=UTC))
    assert_error(approve_plan(client, product, plan), 409, "plan_week_passed")


def test_pausing_holds_the_tasks_back(world):
    _, client, product, _ = world
    plan = manual_plan(client, product)
    path = url(product, f"/weekly-plans/{plan['id']}")
    assert_error(client.post(f"{path}/pause"), 409, "plan_not_approved")
    approve_plan(client, product, plan)
    assert client.post(f"{path}/pause").json()["status"] == "paused"
    task = client.get(url(product, "/tasks")).json()["results"][0]
    assert_error(act(client, product, task, "start"), 409, "plan_paused")
    assert client.post(f"{path}/resume").json()["status"] == "active"
    assert act(client, product, task, "start").status_code == 200


def test_a_finished_week_shows_as_completed(world, monkeypatch):
    _, client, product, _ = world
    plan = manual_plan(client, product)
    approve_plan(client, product, plan)
    assert get_plan(client, product, plan["id"])["state"] == "active"
    freeze(monkeypatch, datetime(2027, 1, 20, tzinfo=UTC))
    listed = client.get(url(product, "/weekly-plans")).json()["results"]
    assert listed[0]["state"] == "completed"


def test_an_editor_writes_but_cannot_approve(world):
    _, _, product, _ = world
    editor = client_for(add_member(product.workspace, "ed@example.com", "editor").user)
    plan = manual_plan(editor, product)
    assert_error(approve_plan(editor, product, plan), 403, "permission_denied")
    path = url(product, f"/weekly-plans/{plan['id']}")
    for action in ("reject", "pause", "resume"):
        assert_error(editor.post(f"{path}/{action}"), 403, "permission_denied")
    task = new_task(editor, product, channel="telegram")
    response = act(
        editor, product, task, "schedule", scheduled_at="2027-01-05T10:00:00Z", approve=True
    )
    assert_error(response, 403, "permission_denied")
    waiting = act(editor, product, task, "schedule", scheduled_at="2027-01-05T10:00:00Z").json()
    assert waiting["status"] == "waiting_for_approval"
    assert_error(act(editor, product, waiting, "approve"), 403, "permission_denied")


def test_drafts_and_waiting_tasks_count_as_pending_approvals(world):
    _, client, product, _ = world
    manual_plan(client, product)
    task = new_task(client, product, channel="telegram", scheduled_at="2027-01-05T10:00:00Z")
    assert task["status"] == "waiting_for_approval"
    overview = client.get(url(product, "/agent")).json()
    assert overview["metrics"]["waiting_for_approval"]["value"] == 2
    activation = next(
        item for item in controls.APPROVAL_REQUIRED if item["key"] == "weekly_plan_activation"
    )
    assert activation["available"]


# The strategy screen


def test_approve_and_generate_week_01(provider, deliver):
    _, client, product = ready_world()
    version = drafted(client, product, provider, deliver)
    provider.queue(answer(week_plan()))
    with deliver():
        response = client.post(
            url(product, f"/strategies/versions/{version['id']}/approve"),
            {
                "number": version["number"],
                "content_hash": version["content_hash"],
                "generate_week_01": True,
            },
        )
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "active" and body["week_generation"]["error"] is None
    plan = WeeklyPlan.objects.get()
    assert str(plan.run_id) == body["week_generation"]["run_id"] and plan.week_number == 1


def approve_and_generate(client, product, version):
    return client.post(
        url(product, f"/strategies/versions/{version['id']}/approve"),
        {
            "number": version["number"],
            "content_hash": version["content_hash"],
            "generate_week_01": True,
        },
    )


@pytest.mark.parametrize(
    "blocked", ["agent_paused", "ai_budget_exceeded", "ai_not_configured", "throttled"]
)
def test_the_strategy_is_approved_when_the_week_cannot_start(provider, deliver, blocked):
    _, client, product = ready_world()
    version = drafted(client, product, provider, deliver)
    if blocked == "agent_paused":
        client.post(url(product, "/agent/pause"))
    elif blocked == "ai_budget_exceeded":
        spend_everything(client, product)
    elif blocked == "throttled":
        for _ in range(PRODUCT_STARTS_PER_HOUR):
            ratelimit.hit("run-start", str(product.pk), 100, 60 * 60)
    else:
        ModelRoute.objects.all().delete()
    response = approve_and_generate(client, product, version)
    assert response.status_code == 200, response.content
    week = response.json()["week_generation"]
    assert week["run_id"] is None and week["error"]["code"] == blocked
    assert ("retry_after" in week["error"]) == (blocked == "throttled")
    assert StrategyVersion.objects.get(pk=version["id"]).status == "active"
    assert not PlanBrief.objects.exists()


@pytest.mark.parametrize(
    ("meanwhile", "code"), [("archived", "product_archived"), ("removed", "not_found")]
)
def test_the_approval_is_answered_when_things_change_right_after_it(
    provider, deliver, monkeypatch, meanwhile, code
):
    owner, client, product = ready_world()
    version = drafted(client, product, provider, deliver)
    real = plans.generate_first_week

    def later(user, product_id):
        if meanwhile == "archived":
            Product.objects.filter(pk=product_id).update(status="archived")
        else:
            Membership.objects.filter(user=owner).delete()
        return real(user, product_id)

    monkeypatch.setattr(plans, "generate_first_week", later)
    response = approve_and_generate(client, product, version)
    assert response.status_code == 200, response.content
    assert response.json()["status"] == "active"
    assert response.json()["week_generation"]["error"]["code"] == code


def test_an_unexpected_error_of_the_generation_is_not_hidden(provider, deliver, monkeypatch):
    _, client, product = ready_world()
    version = drafted(client, product, provider, deliver)

    def broken(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(plans, "generate", broken)
    client.raise_request_exception = False
    response = approve_and_generate(client, product, version)
    assert_error(response, 500, "server_error")


# Deleting


@pytest.mark.django_db(transaction=True)
def test_a_product_with_approved_work_can_be_deleted(provider, deliver):
    """RESTRICT keys and the triggers that keep approved rows let the whole product go."""
    _, client, product, version = strategy_world(provider, deliver)
    plan = proposed_plan(client, product, provider, deliver)
    assert approve_plan(client, product, plan).status_code == 200
    first = Task.objects.get(plan_key="t1")
    new_task(client, product, plan_id=plan["id"], depends_on=[str(first.pk)])
    copy = client.post(url(product, f"/strategies/versions/{version['id']}/draft"))
    assert copy.status_code == 201, copy.content
    assert TaskDependency.objects.count() == 3

    response = client.delete(
        f"/api/v1/products/{product.pk}", {"confirm_name": product.name}, format="json"
    )
    assert response.status_code == 204, response.content
    for model in (Product, StrategyVersion, WeeklyPlan, PlanBrief, Task, TaskDependency):
        assert not model.objects.exists(), model


def test_a_newer_strategy_leaves_earlier_plans_alone(world, provider, deliver):
    _, client, product, old = world
    plan = manual_plan(client, product)
    approve_plan(client, product, plan)
    copy = client.post(url(product, f"/strategies/versions/{old['id']}/draft")).json()
    path = url(product, f"/strategies/versions/{old['id']}/compare/{copy['id']}")
    assert "1 approved weekly plan(s)" in client.get(path).json()["impact"]
    assert approve(client, product, copy).status_code == 200
    assert get_plan(client, product, plan["id"])["strategy_version"]["id"] == old["id"]
    assert manual_plan(client, product)["strategy_version"]["id"] == copy["id"]


# Times


@pytest.mark.parametrize(
    ("day_of", "clock", "utc"),
    [
        # Europe/Berlin moves the clocks on 28 March 2027 and on 31 October 2027.
        ("2027-03-27", "10:00", "2027-03-27T09:00"),
        ("2027-03-28", "10:00", "2027-03-28T08:00"),
        ("2027-03-28", "02:30", "2027-03-28T01:30"),  # skipped: an hour later
        ("2027-10-31", "02:30", "2027-10-31T00:30"),  # twice: the first
        ("2027-11-01", "10:00", "2027-11-01T09:00"),
    ],
)
def test_a_time_of_day_across_a_clock_change(day_of, clock, utc):
    product = Product(timezone="Europe/Berlin")
    at = times.to_utc(product, times.date.fromisoformat(day_of), times.clock(clock))
    assert at.strftime("%Y-%m-%dT%H:%M") == utc


def test_a_week_with_a_clock_change_keeps_the_local_times(world):
    """Europe/Berlin springs forward on Sunday 28 March 2027."""
    _, client, product, old = world
    Product.objects.filter(pk=product.pk).update(timezone="Europe/Berlin")
    copy = client.post(url(product, f"/strategies/versions/{old['id']}/draft")).json()
    period = {"starts_on": "2027-03-22", "ends_on": "2027-04-20"}
    changed = put_section(client, product, copy, "period", period).json()
    themes = {"items": [theme("Spring", starts_on="2027-03-22", ends_on="2027-03-28")]}
    changed = put_section(client, product, changed, "themes", themes).json()
    assert approve(client, product, changed).status_code == 200
    late = {"time": "23:30", "channel": "telegram"}
    plan = manual_plan(
        client,
        product,
        ("before", "publishing", "2027-03-27", late),
        ("after", "publishing", "2027-03-28", late),
        week_start="2027-03-22",
    )
    assert plan["week_number"] == 1
    assert approve_plan(client, product, plan).status_code == 200
    stored = {t.plan_key: t.scheduled_at.isoformat() for t in Task.objects.all()}
    assert stored == {
        "before": "2027-03-27T22:30:00+00:00",
        "after": "2027-03-28T21:30:00+00:00",
    }
    # The day of the change is 23 hours long: what is just past it belongs to Monday.
    new_task(client, product, title="Monday", scheduled_at="2027-03-28T22:30:00Z")
    body = client.get(url(product, "/calendar?from=2027-03-28&to=2027-03-28")).json()
    assert [t["title"] for t in body["tasks"]] == ["Task after"]
