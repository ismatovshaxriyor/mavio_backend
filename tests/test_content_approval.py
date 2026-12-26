"""Review, approval, scheduling and the tasks they move."""

import ast
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.content import approval, services
from apps.content.models import Approval, Content
from apps.notifications.models import Notification
from apps.products.models import Product
from apps.strategy import plans
from apps.strategy.models import WeeklyPlan
from apps.tasks import services as tasks
from apps.tasks.models import Task
from tests.agent_helpers import WIRE, answer, get_run, retry, url, world
from tests.helpers import add_member, assert_error, client_for
from tests.product_helpers import connect_channel, fill_product, image_bytes, make_fact
from tests.test_agent_concurrency import hold, race

pytestmark = pytest.mark.django_db

CLEAN = "A short note about our release pages."


def later(days=2) -> datetime:
    return (timezone.now() + timedelta(days=days)).replace(microsecond=0)


class Post:
    """One post of a product, driven through the API."""

    def __init__(self, client, product, body=CLEAN, **fields):
        self.client, self.product = client, product
        connect_channel(product)
        response = client.post(url(product, "/content"), {"title": "Post", "body": body, **fields})
        assert response.status_code == 201, response.content
        self.id = response.json()["id"]

    def path(self, tail=""):
        return url(self.product, f"/content/{self.id}{tail}")

    def get(self):
        return self.client.get(self.path()).json()

    def do(self, action, client=None, **body):
        body.setdefault("version", self.get()["current_version"])
        if "scheduled_at" in body and body["scheduled_at"] is not None:
            body["scheduled_at"] = str(body["scheduled_at"])
        return (client or self.client).post(self.path(f"/{action}"), body, format="json")

    def ok(self, action, **body):
        response = self.do(action, **body)
        assert response.status_code == 200, response.content
        return response.json()

    def edit(self, **changes):
        changes["version"] = self.get()["current_version"]
        response = self.client.post(self.path("/versions"), changes)
        assert response.status_code == 200, response.content
        return response.json()


def new_task(client, product, **fields):
    body = {"title": "Write it", "type": "content_creation", "assignee_type": "user", **fields}
    response = client.post(url(product, "/tasks"), body, format="json")
    assert response.status_code == 201, response.content
    return response.json()


def task_status(task) -> str:
    return Task.objects.get(pk=task["id"]).status


# The flow, and who may


def test_submit_approve_and_schedule(deliver):
    owner, client, product = world()
    editor_user = add_member(product.workspace, "e@example.com", "editor").user
    editor = client_for(editor_user)
    post = Post(editor, product)
    sent = post.ok("submit")
    assert sent["status"] == "needs_review" and sent["submitted_by"] == editor_user.full_name
    assert Notification.objects.filter(recipient=owner, category="approval").count() == 1

    when = later()
    for action, extra in (
        ("approve", {}),
        ("schedule", {"scheduled_at": when}),
        ("request-changes", {"comment": "x"}),
        ("unschedule", {}),
    ):
        assert_error(post.do(action, **extra), 403, "permission_denied")

    post.client = client
    done = post.ok("approve", scheduled_at=when.isoformat())
    assert done["status"] == "scheduled" and done["timezone"] == product.timezone
    held = done["approval"]
    assert held["version"] == 1 and held["channel"] == "telegram"
    assert held["content_hash"] == done["version"]["content_hash"]
    assert held["approved_by"] == owner.full_name
    assert Notification.objects.filter(recipient=editor_user, category="approval").count() == 1
    actions = AuditEvent.objects.filter(target_label="CNT-1").values_list("action", flat=True)
    assert sorted(actions) == ["content.approved", "content.scheduled", "content.submitted"]
    told = [e.summary + str(e.metadata) for e in AuditEvent.objects.all()]
    told += [n.title + n.body for n in Notification.objects.all()]
    assert "release pages" not in str(told)
    assert approval.publishable(Content.objects.get()) is None


def test_request_changes_and_withdraw():
    _, client, product = world()
    post = Post(client, product)
    post.ok("submit")
    back = post.ok("request-changes", comment="Shorter, please")
    assert back["status"] == "changes_requested"
    assert back["change_request"]["comment"] == "Shorter, please"
    assert post.edit(body="Shorter.")["status"] == "draft"
    post.ok("submit")
    assert post.ok("withdraw")["status"] == "draft"
    assert_error(post.do("withdraw"), 409, "nothing_to_withdraw")
    post.ok("approve")
    editor = client_for(add_member(product.workspace, "e@example.com", "editor").user)
    assert_error(post.do("withdraw", client=editor), 403, "permission_denied")
    assert post.ok("withdraw")["status"] == "draft"


def test_a_stale_version_is_never_approved():
    _, client, product = world()
    post = Post(client, product)
    post.edit(body="Another text.")
    assert_error(post.do("approve", version=1), 409, "version_conflict")


def test_checks_are_run_again_at_approval():
    _, client, product = world()
    fact = make_fact(product, value="Used by 500 teams")
    post = Post(client, product, body="Used by 500 teams.")
    post.ok("submit")
    type(fact).objects.filter(pk=fact.pk).update(status="needs_review")
    assert_error(post.do("approve"), 409, "checks_blocking")
    assert not Approval.objects.exists()


def test_every_warning_is_acknowledged_for_this_version():
    _, client, product = world()
    post = Post(client, product, body="Our guarantee is on the release pages.")
    response = post.do("approve")
    assert_error(response, 409, "warnings_unacknowledged")
    [key] = response.json()["error"]["details"]["keys"]
    assert key.startswith("sensitive_topic:promise:")
    client.post(post.path("/versions/1/checks/acknowledge"), {"key": key})
    post.edit(title="Renamed")
    assert_error(post.do("approve"), 409, "warnings_unacknowledged")
    client.post(post.path("/versions/2/checks/acknowledge"), {"key": key})
    assert post.ok("approve")["status"] == "approved"


@pytest.mark.parametrize("change", ["body", "title", "image", "restore"])
def test_any_new_version_ends_the_approval(change):
    _, client, product = world()
    post = Post(client, product)
    post.edit(body="Second.")
    post.ok("approve", scheduled_at=later().isoformat())
    if change == "image":
        body = {"version": 2, "file": _png()}
        assert client.post(post.path("/image"), body, format="multipart").status_code == 200
    elif change == "restore":
        client.post(post.path("/restore"), {"version": 2, "from_version": 1})
    else:
        post.edit(**{change: "Changed"})
    now = post.get()
    assert now["status"] == "draft" and now["approval"] is None and now["scheduled_at"] is None
    assert Approval.objects.count() == 1  # the record stays
    assert AuditEvent.objects.filter(action="content.approval_ended").count() == 1
    assert approval.publishable(Content.objects.get()) == "not_scheduled"


def _png():
    from django.core.files.uploadedfile import SimpleUploadedFile

    return SimpleUploadedFile("a.png", image_bytes((8, 8)), content_type="image/png")


def test_labels_alone_keep_the_approval():
    _, client, product = world()
    post = Post(client, product)
    post.ok("approve")
    assert post.edit(pillar="News")["status"] == "approved"


# Time


def test_the_time_is_checked_and_a_new_one_needs_an_approver():
    _, client, product = world()
    post = Post(client, product)
    assert_error(post.do("schedule", scheduled_at=later()), 409, "not_approved")
    past = timezone.now() - timedelta(minutes=1)
    assert_error(post.do("approve", scheduled_at=past), 400, "validation_error")
    naive = post.do("approve", scheduled_at="2030-01-01T10:00:00")
    assert_error(naive, 400, "validation_error")
    post.ok("approve", scheduled_at=later().isoformat())
    post.ok("approve", scheduled_at=post.get()["scheduled_at"])  # already so
    assert Approval.objects.count() == 1
    moved = post.ok("schedule", scheduled_at=later(3).isoformat())
    assert moved["status"] == "scheduled" and Approval.objects.count() == 2
    assert post.ok("unschedule")["status"] == "draft"
    assert_error(post.do("unschedule"), 409, "not_scheduled")


def _spring_forward(zone) -> date:
    """The last Sunday of March of next year."""
    day = date(timezone.now().year + 1, 3, 31)
    return day - timedelta(days=(day.weekday() + 1) % 7)


def test_times_stay_right_over_a_change_of_the_clocks():
    _, client, product = world()
    Product.objects.filter(pk=product.pk).update(timezone="Europe/Berlin")
    zone = ZoneInfo("Europe/Berlin")
    day = _spring_forward(zone)
    before = datetime.combine(day, datetime.min.time(), tzinfo=zone).replace(hour=1, minute=30)
    after = before.replace(hour=23, minute=30)
    for when in (before, after):
        post = Post(client, product)
        shown = post.ok("approve", scheduled_at=when.isoformat())
        assert datetime.fromisoformat(shown["scheduled_at"]) == when
        assert shown["timezone"] == "Europe/Berlin"
    assert before.astimezone(UTC).utcoffset() != (after - before)
    days = {"from": day.isoformat(), "to": day.isoformat()}
    listed = client.get(url(product, "/calendar"), days).json()["posts"]
    assert len(listed) == 2
    stored = Approval.objects.order_by("scheduled_at").values_list("scheduled_at", flat=True)
    assert [s.astimezone(zone).hour for s in stored] == [1, 23]
    assert stored[1] - stored[0] == timedelta(hours=21)  # one hour is skipped that day


# Tasks


def test_a_writing_task_follows_its_post():
    _, client, product = world()
    task = new_task(client, product)
    needs = new_task(client, product, title="Then this", type="research", depends_on=[task["id"]])
    post = Post(client, product, task_id=task["id"])
    post.ok("submit")
    assert task_status(task) == "waiting_for_approval"
    post.ok("request-changes", comment="x")
    assert task_status(task) == "planned"
    post.ok("submit")
    post.ok("approve")
    assert task_status(task) == "completed" and task_status(needs) == "planned"


def test_a_publishing_task_has_the_time_of_its_post():
    _, client, product = world()
    task = new_task(client, product, type="publishing", channel="telegram")
    post = Post(client, product, task_id=task["id"])
    when = later()
    post.ok("approve", scheduled_at=when.isoformat())
    stored = Task.objects.get(pk=task["id"])
    assert stored.scheduled_at == when == stored.approved_for and stored.status == "scheduled"
    second = Post(client, product, task_id=task["id"], body="Another note.")
    again = second.do("approve", scheduled_at=later(4))
    assert_error(again, 409, "task_has_scheduled_post")

    moved = client.post(
        url(product, f"/tasks/{task['id']}/schedule"),
        {"version": stored.version, "scheduled_at": later(5).isoformat()},
        format="json",
    )
    assert moved.status_code == 200, moved.content
    assert post.get()["status"] == "draft"
    post.ok("approve", scheduled_at=later(6).isoformat())
    post.ok("unschedule")
    assert task_status(task) == "waiting_for_approval"


def test_a_cancelled_task_ends_the_approval_and_takes_none():
    _, client, product = world()
    task = new_task(client, product, type="publishing", channel="telegram")
    post = Post(client, product, task_id=task["id"])
    post.ok("approve", scheduled_at=later().isoformat())
    version = Task.objects.get().version
    body = {"version": version, "scope": "task"}
    assert client.post(url(product, f"/tasks/{task['id']}/cancel"), body).status_code == 200
    assert post.get()["status"] == "draft"
    assert_error(post.do("approve"), 409, "task_cancelled")


def test_a_paused_plan_takes_no_time():
    _, client, product = world()
    fill_product(product)
    post = Post(client, product)
    Content.objects.filter(pk=post.id).update(plan=WeeklyPlan.objects.get())
    post.ok("approve", scheduled_at=later().isoformat())
    WeeklyPlan.objects.update(
        status="paused", approved_at=timezone.now(), approved_by_name="x", complete=True
    )
    assert approval.publishable(Content.objects.get(pk=post.id)) == "plan_paused"
    assert_error(post.do("schedule", scheduled_at=later(3)), 409, "plan_paused")


def test_publishable_rechecks_the_facts_and_the_task_time():
    _, client, product = world()
    fact = make_fact(product, value="Used by 500 teams")
    task = new_task(client, product, type="publishing", channel="telegram")
    post = Post(client, product, task_id=task["id"], body="Used by 500 teams.")
    post.ok("approve", scheduled_at=later().isoformat())
    content = Content.objects.get()
    assert approval.publishable(content) is None
    Task.objects.update(scheduled_at=later(9), approved_for=later(9))
    assert approval.publishable(content) == "time_changed"
    Task.objects.update(
        scheduled_at=Approval.objects.get().scheduled_at,
        approved_for=Approval.objects.get().scheduled_at,
    )
    type(fact).objects.update(status="needs_review")
    assert approval.publishable(content) == "checks_blocking"


# Lists


def test_lists_counters_and_pending_approvals():
    _, client, product = world()
    task = new_task(client, product)
    Post(client, product, task_id=task["id"]).ok("submit")
    Post(client, product).ok("approve")
    Post(client, product).ok("approve", scheduled_at=later().isoformat())
    Post(client, product)
    counts = client.get(url(product, "/content/summary")).json()
    assert counts == {
        "total": 4,
        "draft": 1,
        "changes_requested": 0,
        "needs_review": 1,
        "approved": 1,
        "scheduled": 1,
    }
    for name in ("draft", "needs_review", "approved", "scheduled"):
        found = client.get(url(product, "/content"), {"status": name}).json()["results"]
        assert [item["status"] for item in found] == [name]
    from apps.agent.selectors import waiting_for_approval

    # The post in review and its waiting task are one thing to approve.
    assert waiting_for_approval([product])[product.pk] == 1


# Mavio's own writing tasks


def draft(**changes):
    return {
        "title": "Note",
        "headline": "A note on release pages",
        "paragraphs": ["Readers find what changed on one page."],
        "call_to_action": "",
        **changes,
    }


def start(client, product, task, deliver):
    version = Task.objects.get(pk=task["id"]).version
    with deliver():
        return client.post(url(product, f"/tasks/{task['id']}/start"), {"version": version})


def test_mavio_runs_its_writing_task(provider, deliver):
    _, client, product = world()
    task = new_task(client, product, assignee_type="mavio")
    provider.queue(*[WIRE.error(500)] * 3)
    assert start(client, product, task, deliver).status_code == 200
    assert task_status(task) == "failed"
    run = client.get(url(product, "/runs")).json()["results"][0]
    provider.replies.clear()
    provider.queue(answer(draft()))
    assert retry(client, run["id"], deliver)["status"] == "completed"
    assert task_status(task) == "in_progress"
    content = Content.objects.get()
    assert str(content.task_id) == task["id"]
    assert get_run(client, run["id"])["status"] == "completed"


def test_a_paused_agent_starts_no_writing_task(provider, deliver):
    _, client, product = world()
    task = new_task(client, product, assignee_type="mavio")
    client.post(url(product, "/agent/pause"))
    assert_error(start(client, product, task, deliver), 409, "agent_paused")
    assert task_status(task) == "planned" and provider.bodies() == []


# No way from the agent to an approval


def test_no_pipeline_or_agent_code_can_approve_or_schedule():
    root = Path(__file__).resolve().parents[1] / "apps"
    files = [
        *(root / "agent").rglob("*.py"),
        root / "content/drafts.py",
        root / "content/voiding.py",
        root / "tasks/states.py",
    ]
    for path in files:
        if "migrations" in path.parts:
            continue
        tree = ast.parse(path.read_text())
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                imported |= {f"{node.module}.{alias.name}" for alias in node.names}
            elif isinstance(node, ast.Import):
                imported |= {alias.name for alias in node.names}
        assert not any("approval" in name or name.endswith(".Approval") for name in imported), path
        assert "apps.content.services" not in imported, path
        assert "apps.tasks.services" not in imported, path
        called = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        assert not called & {"approve", "schedule", "approvals"}, path
        given = [
            target
            for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            and not (isinstance(node.value, ast.Constant) and node.value.value is None)
            for target in node.targets
            if isinstance(target, ast.Attribute) and target.attr in ("approval", "approved_for")
        ]
        assert not given, path


# The database, whatever the code does


def test_the_database_holds_approvals():
    _, client, product = world()
    post, other = Post(client, product), Post(client, product, body="Another note.")
    post.ok("approve")
    held = Approval.objects.get()

    def refused(action, message):
        with pytest.raises(DatabaseError, match=message), transaction.atomic():
            action()

    refused(lambda: Approval.objects.update(approved_by_name="x"), "immutable")
    refused(
        lambda: Content.objects.filter(pk=other.id).update(approval=held),
        "only an approval of its current version",
    )
    refused(
        lambda: Content.objects.filter(pk=post.id).update(current_version=2),
        "only an approval of its current version",
    )
    refused(
        lambda: Approval.objects.create(
            content_id=other.id,
            version=held.version,
            content_hash="x",
            channel="telegram",
            approver_id=held.approver_id,
            approved_by_name="x",
        ),
        "its own post",
    )


@pytest.mark.django_db(transaction=True)
def test_the_database_keeps_an_approval_while_its_post_exists(deliver):
    _, client, product = world()
    post = Post(client, product)
    post.ok("approve", scheduled_at=later().isoformat())
    with pytest.raises(DatabaseError, match="goes only with its post"):
        Approval.objects.all().delete()
    with deliver():
        gone = client.delete(url(product), {"confirm_name": product.name})
    assert gone.status_code == 204 and not Approval.objects.exists()


# Several people at once, on PostgreSQL


def _made(owner, product, **fields):
    connect_channel(product)
    return services.create(owner, product.pk, title="Post", body=CLEAN, **fields)


def _approve(owner, product, content, **extra):
    def run():
        approval.approve(owner, product.pk, content.pk, ip=None, version=1, **extra)
        return "approved"

    return run


@pytest.mark.django_db(transaction=True)
def test_two_approvals_make_one(monkeypatch):
    owner, _, product = world()
    content = _made(owner, product)
    hold(monkeypatch, approval, "_confirm")
    assert race(*[_approve(owner, product, content)] * 2) == ["approved"] * 2
    assert Approval.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_an_approval_and_an_edit_never_leave_new_text_approved(monkeypatch):
    owner, _, product = world()
    content = _made(owner, product)
    hold(monkeypatch, approval, "_check_quality")

    def edit():
        services.edit(owner, product.pk, content.pk, version=1, body="Unseen text.")
        return "edited"

    results = race(_approve(owner, product, content), edit)
    assert "edited" in results and results[0] in ("approved", "version_conflict")
    stored = Content.objects.get()
    assert stored.current_version == 2 and stored.approval is None


@pytest.mark.django_db(transaction=True)
def test_an_approval_and_a_cancelled_task_never_both_stand(monkeypatch):
    owner, _, product = world()
    task = tasks.create(
        owner,
        product.pk,
        ip=None,
        title="Post it",
        type="publishing",
        assignee_type="user",
        channel="telegram",
    )
    content = _made(owner, product, task_id=task.pk)
    hold(monkeypatch, approval, "_check_quality")

    def cancel():
        tasks.cancel(owner, product.pk, task.pk, ip=None, version=task.version, scope="task")
        return "cancelled"

    results = race(_approve(owner, product, content, scheduled_at=later()), cancel)
    task.refresh_from_db()
    if task.status == "cancelled":
        assert Content.objects.get().approval is None
    else:
        # The approval came first and moved the task, so the cancel saw an old version.
        assert results == ["approved", "version_conflict"]


@pytest.mark.django_db(transaction=True)
def test_an_approval_and_a_paused_plan(monkeypatch):
    owner, _, product = world()
    fill_product(product)
    plan = WeeklyPlan.objects.get()
    WeeklyPlan.objects.update(
        status="active", approved_at=timezone.now(), approved_by_name="x", complete=True
    )
    content = _made(owner, product)
    Content.objects.filter(pk=content.pk).update(plan=plan)
    hold(monkeypatch, approval, "_check_quality")

    def pause():
        plans.pause(owner, product.pk, plan.pk, ip=None)
        return "paused"

    results = race(_approve(owner, product, content, scheduled_at=later()), pause)
    assert results[0] in ("approved", "plan_paused") and results[1] == "paused"
    # Whichever came first, nothing may go out while the plan is paused.
    assert approval.publishable(content) in ("plan_paused", "not_scheduled")
