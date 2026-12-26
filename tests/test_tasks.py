from datetime import UTC, datetime

import pytest
from django.db import DatabaseError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.core.errors import APIError
from apps.products.models import Product
from apps.tasks import states
from apps.tasks.models import CLOSED, Task, TaskDependency, TaskStatus
from tests.agent_helpers import url
from tests.helpers import add_member, assert_error, client_for, make_product
from tests.plan_helpers import act, get_task, new_task
from tests.strategy_helpers import ready_world

pytestmark = pytest.mark.django_db

SOON, LATER = "2027-01-05T10:00:00Z", "2027-01-06T10:00:00Z"


@pytest.fixture
def world():
    return ready_world()


def test_the_transition_table_covers_every_state():
    assert set(states.TRANSITIONS) == set(TaskStatus)
    for state in CLOSED:
        assert states.TRANSITIONS[state] == set()


@pytest.mark.parametrize("state", list(TaskStatus))
def test_a_transition_outside_the_table_is_refused(world, state):
    _, client, product = world
    task = Task.objects.get(pk=new_task(client, product)["id"])
    for target in TaskStatus:
        task.status = state
        if target == state or target in states.TRANSITIONS[state]:
            continue
        with pytest.raises(APIError) as error:
            states.move(task, target, "edited", "Test")
        assert error.value.code == "transition_not_allowed"


def test_the_life_of_a_manual_task(world):
    _, client, product = world
    task = new_task(client, product)
    assert (task["number"], task["status"], task["cannot_run_reason"]) == ("TSK-1", "planned", None)
    assert_error(act(client, product, task, "complete"), 409, "transition_not_allowed")
    assert_error(act(client, product, task, "retry"), 409, "transition_not_allowed")
    task = act(client, product, task, "start").json()
    assert task["status"] == "in_progress"
    task = act(client, product, task, "fail", note="No answer").json()
    assert (task["status"], task["result_note"]) == ("failed", "No answer")
    task = act(client, product, task, "retry").json()
    task = act(client, product, task, "start").json()
    stale = task | {"version": task["version"] - 1}
    assert_error(act(client, product, stale, "complete"), 409, "version_conflict")
    task = act(client, product, task, "complete").json()
    assert task["status"] == "completed" and task["completed_at"]
    for action, body in (("start", {}), ("schedule", {"scheduled_at": SOON})):
        response = act(client, product, task, action, **body)
        assert response.status_code == 409, response.content
    assert_error(act(client, product, task, "cancel", scope="task"), 409, "task_closed")
    assert [e["action"] for e in task["history"]] == [
        "created",
        "started",
        "failed",
        "retried",
        "started",
        "completed",
    ]


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"type": "publishing", "channel": "telegram"}, "publishing_unavailable"),
        ({"type": "content_review", "assignee_type": "mavio"}, "mavio_cannot_run"),
        ({"type": "research", "assignee_type": "mavio"}, "mavio_cannot_run"),
    ],
)
def test_what_cannot_run_yet_says_so(world, fields, reason):
    _, client, product = world
    task = new_task(client, product, **fields)
    assert task["cannot_run_reason"] == reason
    error = assert_error(act(client, product, task, "start"), 409, "task_cannot_run_yet")
    assert error["details"] == {"reason": reason}


def test_any_change_of_time_needs_approval_again(world):
    _, client, product = world
    task = new_task(client, product, channel="telegram", scheduled_at=SOON, approve=True)
    assert task["status"] == "scheduled" and task["approved"] and task["approved_by"]
    task = act(client, product, task, "schedule", scheduled_at=LATER).json()
    assert task["status"] == "waiting_for_approval" and not task["approved"]
    assert_error(act(client, product, task, "start"), 409, "approval_required")
    # Back to the approved time is a change too.
    task = act(client, product, task, "schedule", scheduled_at=SOON).json()
    assert task["status"] == "waiting_for_approval"
    task = act(client, product, task, "approve").json()
    assert task["status"] == "scheduled" and task["approved"]
    task = act(client, product, task, "schedule", scheduled_at=LATER, approve=True).json()
    assert task["status"] == "scheduled"
    task = act(client, product, task, "schedule", scheduled_at=None).json()
    assert task["status"] == "planned" and task["scheduled_at"] is None
    assert AuditEvent.objects.filter(action="task.approved").count() == 3


def test_the_database_refuses_an_unapproved_scheduled_time(world):
    _, client, product = world
    task = new_task(client, product, channel="telegram", scheduled_at=SOON)
    with pytest.raises(DatabaseError), transaction.atomic():
        Task.objects.filter(pk=task["id"]).update(status="scheduled")


def test_times_need_an_offset_and_must_be_ahead(world, monkeypatch):
    _, client, product = world
    task = new_task(client, product)
    for value in ("2027-01-05T10:00:00", "2020-01-01T00:00:00Z"):
        response = act(client, product, task, "schedule", scheduled_at=value)
        assert_error(response, 400, "validation_error")
    task = new_task(client, product, channel="telegram", scheduled_at=SOON)
    monkeypatch.setattr(timezone, "now", lambda: datetime(2027, 1, 7, tzinfo=UTC))
    assert_error(act(client, product, task, "approve"), 409, "time_passed")


def test_a_task_waits_for_what_it_depends_on(world):
    _, client, product = world
    first = new_task(client, product)
    second = new_task(client, product, depends_on=[first["id"]])
    assert second["status"] == "blocked"
    assert [ref["number"] for ref in second["depends_on"]] == ["TSK-1"]
    error = assert_error(act(client, product, second, "start"), 409, "task_blocked")
    assert error["details"] == {"depends_on": [first["id"]]}
    first = act(client, product, first, "start").json()
    act(client, product, first, "complete")
    assert get_task(client, product, second["id"])["status"] == "planned"


def test_dependencies_form_no_circle_and_stay_in_the_product(world):
    _, client, product = world
    first = new_task(client, product)
    second = new_task(client, product, depends_on=[first["id"]])
    third = new_task(client, product, depends_on=[second["id"]])
    path = url(product, f"/tasks/{first['id']}")
    response = client.patch(path, {"version": first["version"], "depends_on": [third["id"]]})
    assert_error(response, 409, "dependency_cycle")
    response = client.patch(path, {"version": first["version"], "depends_on": [first["id"]]})
    assert_error(response, 400, "validation_error")
    other = make_product(product.workspace, "Other")
    foreign = new_task(client, other)
    response = client.patch(path, {"version": first["version"], "depends_on": [foreign["id"]]})
    assert_error(response, 400, "validation_error")
    with pytest.raises(DatabaseError), transaction.atomic():
        TaskDependency.objects.create(task_id=first["id"], depends_on_id=foreign["id"])


def test_cancelling_tells_what_it_affects_first(world):
    _, client, product = world
    first = new_task(client, product)
    second = new_task(client, product, depends_on=[first["id"]])
    third = new_task(client, product, depends_on=[second["id"]])
    path = url(product, f"/tasks/{first['id']}/cancel-impact")
    impact = client.get(path).json()
    assert impact["scopes"] == ["task"]
    assert [t["id"] for t in impact["blocked_by_cancelling"]] == [second["id"], third["id"]]
    assert_error(act(client, product, first, "cancel", scope="attempt"), 409, "nothing_to_stop")
    running = act(client, product, first, "start").json()
    assert client.get(path).json()["scopes"] == ["attempt", "task"]
    stopped = act(client, product, running, "cancel", scope="attempt").json()
    assert stopped["status"] == "planned"
    cancelled = act(client, product, stopped, "cancel", scope="task").json()
    assert cancelled["status"] == "cancelled"
    assert get_task(client, product, second["id"])["status"] == "blocked"
    assert AuditEvent.objects.filter(action="task.cancelled").count() == 1


def test_editing_what_was_approved_takes_the_approval_away(world):
    _, client, product = world
    task = new_task(client, product, scheduled_at=SOON)
    assert task["status"] == "scheduled" and not task["requires_approval"]
    path = url(product, f"/tasks/{task['id']}")
    task = client.patch(path, {"version": task["version"], "channel": "telegram"}).json()
    assert task["status"] == "waiting_for_approval" and task["requires_approval"]


def test_the_list_filters_and_counts(world):
    owner, client, product = world
    new_task(client, product, assignee_id=str(owner.pk), priority="high")
    new_task(client, product, type="research", assignee_type="mavio")
    new_task(client, product, channel="telegram", scheduled_at=SOON)
    listed = client.get(url(product, "/tasks?assignee=me")).json()["results"]
    assert [t["number"] for t in listed] == ["TSK-1"]
    listed = client.get(url(product, "/tasks?attention=true")).json()["results"]
    assert [t["number"] for t in listed] == ["TSK-3"]
    counts = client.get(url(product, "/tasks/summary")).json()
    assert counts == {
        "total": 3,
        "completed": 0,
        "in_progress": 0,
        "needs_attention": 1,
        "assigned_to_mavio": 1,
        "assigned_to_me": 1,
    }


def test_only_a_member_of_the_product_is_assigned(world):
    owner, client, product = world
    viewer = add_member(product.workspace, "v@example.com", "viewer").user
    response = client.post(
        url(product, "/tasks"),
        {"title": "A", "type": "research", "assignee_type": "user", "assignee_id": str(viewer.pk)},
    )
    assert_error(response, 400, "validation_error")
    body = {"title": "A", "type": "research", "assignee_type": "mavio"}
    response = client.post(url(product, "/tasks"), {**body, "assignee_id": str(owner.pk)})
    assert_error(response, 400, "validation_error")
    mine = new_task(client, product, assignee_id=str(owner.pk))
    path = url(product, f"/tasks/{mine['id']}")
    moved = client.patch(path, {"version": mine["version"], "assignee_type": "mavio"}).json()
    assert moved["assignee"] == {"type": "mavio", "id": None, "name": None}
    reader = client_for(viewer)
    assert reader.get(url(product, "/tasks")).status_code == 200
    response = reader.post(url(product, "/tasks"), {})
    assert_error(response, 403, "permission_denied")


# Calendar


def test_the_calendar_takes_days_of_the_product(world):
    _, client, product = world
    Product.objects.filter(pk=product.pk).update(timezone="Asia/Tashkent")
    # 23:30 on 31 January in Tashkent, and 00:30 on 1 February.
    new_task(client, product, title="In", scheduled_at="2027-01-31T18:30:00Z")
    new_task(client, product, title="Out", scheduled_at="2027-01-31T19:30:00Z")
    new_task(client, product, title="Due", deadline_at="2027-01-10T09:00:00+05:00")
    body = client.get(url(product, "/calendar?from=2027-01-01&to=2027-01-31")).json()
    assert body["timezone"] == "Asia/Tashkent"
    assert sorted(t["title"] for t in body["tasks"]) == ["Due", "In"]
    assert [t["title"] for t in body["unscheduled"]] == ["Due"]
    assert body["unscheduled_count"] == 1


@pytest.mark.parametrize(
    "query",
    [
        "from=2027-01-01",
        "from=2027-01-02&to=2027-01-01",
        "from=2027-01-01&to=2027-04-01",
        "from=today&to=tomorrow",
    ],
)
def test_the_calendar_range_is_bounded(world, query):
    _, client, product = world
    assert_error(client.get(url(product, f"/calendar?{query}")), 400, "validation_error")


@pytest.mark.parametrize("path", ["/calendar?from=2027-01-01&to=2027-01-31", "/tasks"])
def test_more_tasks_need_no_more_queries(world, path):
    owner, client, product = world

    def add():
        first = new_task(client, product, scheduled_at=SOON, assignee_id=str(owner.pk))
        new_task(client, product, depends_on=[first["id"]], deadline_at=LATER)

    def queries():
        with CaptureQueriesContext(connection) as captured:
            assert client.get(url(product, path)).status_code == 200
        return len(captured)

    add()
    few = queries()
    for _ in range(4):
        add()
    assert queries() == few
