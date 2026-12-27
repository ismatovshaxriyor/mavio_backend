"""What the clock starts by itself: only by the switch, once, and never past a pause or the
budget."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, time, timedelta

import pytest
from django.db import connection
from django.utils import timezone

from apps.agent import alerts, automation
from apps.agent.models import AgentRun, AgentState, ScheduledAttempt
from apps.ai.models import AIModel
from apps.content.models import ContentBrief
from apps.notifications.models import Notification
from apps.strategy.models import WeeklyPlan
from apps.tasks import times
from apps.tasks.models import Task
from apps.usage.models import Budget
from tests.agent_helpers import WIRE, answer, url, world
from tests.helpers import add_member

pytestmark = pytest.mark.django_db

APPROVED = {"approved_at": timezone.now(), "approved_by_name": "Owner", "approved_hash": "0" * 64}

POST = {
    "title": "A tip",
    "headline": "Release notes without the writing",
    "paragraphs": ["Acme writes them from merged pull requests."],
    "call_to_action": "",
    "not_done": [],
}


def switched(product, **values):
    AgentState.objects.update_or_create(product=product, defaults=values)


def tick(commits):
    with commits(execute=True):
        automation.make_due()


@pytest.fixture
def shop(provider):
    _, client, product = world()
    return client, product


@pytest.fixture
def planning(shop):
    """The planning moment of this week has passed."""
    client, product = shop
    switched(product, auto_weekly_plan=True, planning_day="monday", planning_time=time(0, 0))
    return client, product


def test_nothing_is_started_without_a_switch(shop, provider, django_capture_on_commit_callbacks):
    _, product = shop
    switched(product, planning_day="monday", planning_time=time(0, 0))

    tick(django_capture_on_commit_callbacks)

    assert not AgentRun.objects.exists() and not ScheduledAttempt.objects.exists()


def test_a_skipped_plan_says_why_and_is_not_tried_again(
    planning, provider, django_capture_on_commit_callbacks
):
    client, product = planning

    tick(django_capture_on_commit_callbacks)
    tick(django_capture_on_commit_callbacks)

    [attempt] = client.get(url(product, "/agent/preferences")).json()["automation"]
    assert (attempt["kind"], attempt["reason"]) == ("weekly_plan", "strategy_not_active")
    assert provider.requests == [] and not WeeklyPlan.objects.exists()


@pytest.mark.parametrize(
    "today, weeks",
    [("2026-12-21", ["2026-12-21"]), ("2026-12-25", ["2026-12-28"])],
)
def test_a_week_that_is_nearly_over_is_not_planned(
    planning, monkeypatch, django_capture_on_commit_callbacks, today, weeks
):
    monkeypatch.setattr(times, "today", lambda product: date.fromisoformat(today))

    tick(django_capture_on_commit_callbacks)

    found = ScheduledAttempt.objects.values_list("week_start", flat=True)
    assert [day.isoformat() for day in found] == weeks


def test_a_planning_moment_that_has_not_come_belongs_to_last_week(
    planning, monkeypatch, django_capture_on_commit_callbacks
):
    _, product = planning
    switched(product, planning_day="sunday")
    # The hour too, and not only the day: both decide whether the moment has come.
    monkeypatch.setattr(timezone, "now", lambda: datetime(2026, 12, 21, 12, tzinfo=UTC))

    tick(django_capture_on_commit_callbacks)

    assert ScheduledAttempt.objects.get().key == "2026-12-20"


def planned(product, week):
    from apps.strategy.models import StrategyVersion

    strategy = StrategyVersion.objects.filter(product=product).first()
    strategy = strategy or StrategyVersion.objects.create(
        product=product,
        major=1,
        minor=0,
        status="active",
        author="person",
        content={},
        created_by_name="Owner",
        complete=True,
        **APPROVED,
    )
    return WeeklyPlan.objects.create(
        product=product,
        strategy_version=strategy,
        number=WeeklyPlan.objects.count() + 1,
        week_start=week,
        week_number=1,
        content={},
        status="active",
        created_by_name="Owner",
        complete=True,
        **APPROVED,
    )


@pytest.fixture
def writing(shop):
    """A writing task of Mavio in an active plan, due tomorrow."""
    client, product = shop
    switched(product, auto_content_drafts=True)
    plan = planned(product, times.monday(times.today(product)))

    def made(due=timedelta(hours=20), **fields):
        values = {
            "product": product,
            "plan": plan,
            "number": Task.objects.count() + 1,
            "title": "Write a tip",
            "type": "content_creation",
            "assignee_type": "mavio",
            "requires_approval": True,
            "created_by_name": "Owner",
            "deadline_at": timezone.now() + due,
        }
        return Task.objects.create(**{**values, **fields})

    return client, product, made


def test_a_due_writing_task_is_drafted_once(writing, provider, django_capture_on_commit_callbacks):
    client, product, made = writing
    task = made()
    provider.queue(answer(POST))

    tick(django_capture_on_commit_callbacks)
    tick(django_capture_on_commit_callbacks)

    run = AgentRun.objects.get()
    assert (run.trigger, run.status, run.requested_by) == ("scheduled", "completed", None)
    body = client.get(url(product, f"/tasks/{task.pk}")).json()
    assert body["posts"][0]["status"] == "draft" and body["status"] == "in_progress"


@pytest.mark.parametrize(
    "fields",
    [
        {"due": timedelta(hours=-1)},
        {"due": timedelta(days=5)},
        {"assignee_type": "user"},
        {"type": "research"},
        {"status": "completed"},
        {"status": "blocked"},
        {"plan": None},
    ],
)
def test_other_tasks_are_left_alone(writing, django_capture_on_commit_callbacks, fields):
    _, _, made = writing
    made(**fields)

    tick(django_capture_on_commit_callbacks)

    assert not AgentRun.objects.exists()


def test_a_task_a_person_touched_is_theirs(writing, django_capture_on_commit_callbacks):
    client, product, made = writing
    task = made()
    client.patch(url(product, f"/tasks/{task.pk}"), {"version": 1, "title": "Mine"})

    tick(django_capture_on_commit_callbacks)

    assert not AgentRun.objects.exists()


def test_a_day_has_a_limit(writing, provider, django_capture_on_commit_callbacks):
    _, _, made = writing
    for _ in range(automation.DRAFTS_PER_DAY + 2):
        made()
    provider.queue(*(answer(POST) for _ in range(automation.DRAFTS_PER_DAY)))

    for _ in range(automation.DRAFTS_PER_DAY + 2):
        tick(django_capture_on_commit_callbacks)

    assert AgentRun.objects.count() == automation.DRAFTS_PER_DAY


def test_a_task_waits_while_another_post_is_written(writing, django_capture_on_commit_callbacks):
    _, _, made = writing
    made()
    made()
    with django_capture_on_commit_callbacks():  # no worker takes it
        automation.make_due()

    tick(django_capture_on_commit_callbacks)

    assert ScheduledAttempt.objects.count() == 1


def test_pause_holds_drafts_until_it_ends(writing, provider, django_capture_on_commit_callbacks):
    _, product, made = writing
    made()
    switched(product, status="paused")
    tick(django_capture_on_commit_callbacks)
    assert not ScheduledAttempt.objects.exists()

    switched(product, status="active")
    provider.queue(answer(POST))
    tick(django_capture_on_commit_callbacks)

    assert AgentRun.objects.count() == 1


def test_a_spent_budget_stops_it_with_a_reason(
    writing, provider, django_capture_on_commit_callbacks
):
    _, product, made = writing
    task = made()
    Budget.objects.update_or_create(workspace=product.workspace, defaults={"monthly_limit": 0})

    tick(django_capture_on_commit_callbacks)

    assert ScheduledAttempt.objects.get().reason == "ai_budget_exceeded"
    assert provider.requests == []
    task.refresh_from_db()
    assert task.status == "planned"


@pytest.mark.django_db(transaction=True)
def test_two_workers_start_one_draft(provider, monkeypatch):
    from apps.agent import services

    _, client, product = world()
    switched(product, auto_weekly_plan=True, planning_day="monday", planning_time=time(0, 0))
    monkeypatch.setattr(services, "_dispatch", lambda run: None)

    def work(_):
        try:
            automation.make_due()
        finally:
            connection.close()

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(work, range(2)))

    assert ScheduledAttempt.objects.count() == 1


def test_a_refused_start_leaves_nothing_behind(writing, django_capture_on_commit_callbacks):
    _, _, made = writing
    task = made()
    AIModel.objects.update(enabled=False)

    tick(django_capture_on_commit_callbacks)

    assert ScheduledAttempt.objects.get().reason == "ai_not_configured"
    task.refresh_from_db()
    assert task.status == "planned" and not ContentBrief.objects.exists()


def told(cause_words):
    return Notification.objects.filter(
        title="Automatic work did not happen", body__contains=cause_words
    )


def test_those_who_can_act_are_told_once_a_day(writing, django_capture_on_commit_callbacks):
    _, product, made = writing
    made()
    made()
    add_member(product.workspace, "e@example.com", "editor")
    AIModel.objects.update(enabled=False)

    tick(django_capture_on_commit_callbacks)
    tick(django_capture_on_commit_callbacks)

    assert ScheduledAttempt.objects.count() == 2
    [note] = told("No AI model is set up.")
    assert note.recipient == product.workspace.memberships.get(role="owner").user


def test_a_failed_scheduled_run_is_told(writing, provider, django_capture_on_commit_callbacks):
    _, _, made = writing
    made()
    provider.queue(WIRE.error(503))

    tick(django_capture_on_commit_callbacks)

    [note] = Notification.objects.filter(title="Automatic work did not happen")
    assert note.target_type == "run" and str(AgentRun.objects.get().pk) == note.target_id


def test_a_harmless_skip_tells_nobody(planning, django_capture_on_commit_callbacks):
    _, product = planning
    monday = times.monday(times.today(product))
    for week in (monday, monday + timedelta(days=7)):
        planned(product, week)

    tick(django_capture_on_commit_callbacks)

    assert ScheduledAttempt.objects.get().reason == "week_planned"
    assert not Notification.objects.filter(title="Automatic work did not happen").exists()


@pytest.mark.parametrize(
    "cause, notes", [("agent_paused", 0), ("run_in_progress", 0), ("strategy_not_active", 1)]
)
def test_only_what_somebody_can_act_on_is_told(cause, notes):
    _, _, product = world()

    alerts.unattended(product, cause)

    assert Notification.objects.count() == notes
