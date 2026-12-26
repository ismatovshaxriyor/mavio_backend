"""Goals: manual and measured numbers, never in one, and pace by a stated rule."""

from datetime import date, timedelta

import pytest
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.reports import goals as progress
from apps.reports.models import Goal, KpiEntry
from apps.tasks import times
from tests.agent_helpers import url, world
from tests.helpers import add_member, client_for
from tests.report_helpers import at, born, publication

pytestmark = pytest.mark.django_db


@pytest.fixture
def shop():
    owner, client, product = world()
    born(product)
    return owner, client, product


def make_goal(product, **fields) -> Goal:
    values = {
        "objective": "grow_signups",
        "kpi": "manual",
        "kpi_label": "Waitlist",
        "target": 100,
        "cadence": "total",
        "timeframe": "30_days",
    }
    goal = Goal.objects.create(product=product, **{**values, **fields})
    Goal.objects.filter(pk=goal.pk).update(created_at=timezone.now() - timedelta(days=14))
    goal.refresh_from_db()
    return goal


def shown(client, product, goal):
    return client.get(url(product, f"/goals/{goal.pk}")).json()


def enter(client, product, goal, value, day=None, **extra):
    day = day or times.today(product)
    path = url(product, f"/goals/{goal.pk}/kpi-entries")
    return client.post(path, {"value": value, "day": day.isoformat(), **extra})


def test_the_latest_entry_is_the_number_and_entries_are_never_added_up(shop):
    _, client, product = shop
    goal = make_goal(product)
    today = times.today(product)
    assert shown(client, product, goal)["current"]["value"] is None
    assert shown(client, product, goal)["progress"]["pace"] == "not_available"

    enter(client, product, goal, 30, today - timedelta(days=3), note="From the sheet")
    enter(client, product, goal, 40, today - timedelta(days=1))
    enter(client, product, goal, 25, today - timedelta(days=5))

    data = shown(client, product, goal)
    assert data["current"] == {
        "value": 40,
        "status": "manual",
        "source": "entered_by_a_person",
        "reason": None,
    }
    # Half of the thirty days have passed: 50 are expected, 40 are there.
    assert data["progress"] == data["progress"] | {
        "percent": 40.0,
        "expected": 50.0,
        "pace": "behind",
    }


def test_a_correction_and_a_removal_leave_a_trace(shop):
    _, client, product = shop
    goal = make_goal(product)
    first = enter(client, product, goal, 30).json()
    path = url(product, f"/goals/{goal.pk}/kpi-entries")

    second = client.patch(f"{path}/{first['id']}", {"value": 33}).json()

    assert (second["value"], second["corrects"], second["state"]) == (33, first["id"], "standing")
    assert client.patch(f"{path}/{first['id']}", {"value": 1}).status_code == 409
    assert shown(client, product, goal)["current"]["value"] == 33

    assert client.delete(f"{path}/{second['id']}").status_code == 204
    assert client.delete(f"{path}/{second['id']}").status_code == 409

    states = {row["value"]: row["state"] for row in client.get(path).json()}
    assert states == {30: "replaced", 33: "removed"}
    assert shown(client, product, goal)["current"]["value"] is None
    assert AuditEvent.objects.filter(action="goal.changed").count() == 3


def test_a_measured_goal_takes_no_numbers_by_hand(shop):
    _, client, product = shop
    goal = make_goal(product, kpi="published_posts", kpi_label="", target=2, cadence="weekly")
    monday = times.monday(times.today(product))
    publication(product, at(monday, 0))
    publication(product, at(monday - timedelta(days=1)))  # last week
    publication(product, at(monday, 0), confirmed=False)  # a person's word

    refused = enter(client, product, goal, 5)

    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "goal_not_manual")
    assert shown(client, product, goal)["current"] == {
        "value": 1,
        "status": "measured",
        "source": "mavio_publishing_log",
        "reason": None,
    }


@pytest.mark.parametrize(
    ("day", "value", "pace"),
    [
        (date(2026, 1, 1), 4, "on_track"),
        (date(2026, 1, 1), 3, "behind"),
        (date(2026, 1, 15), 50, "on_track"),
        (date(2026, 1, 15), 49, "behind"),
        (date(2026, 1, 30), 100, "achieved"),
        (date(2026, 1, 31), 99, "missed"),
    ],
)
def test_pace_at_the_edges(day, value, pace):
    first, last = date(2026, 1, 1), date(2026, 1, 30)
    assert progress._pace(value, 100, first, last, day)["pace"] == pace


def test_an_entry_of_a_day_to_come_and_a_viewer_are_refused(shop):
    _, client, product = shop
    goal = make_goal(product)

    assert (
        enter(client, product, goal, 1, times.today(product) + timedelta(days=1)).status_code == 400
    )
    member = add_member(product.workspace, "v@example.com", "viewer")
    viewer = client_for(member.user)
    assert enter(viewer, product, goal, 1).status_code == 403
    assert viewer.get(url(product, f"/goals/{goal.pk}/kpi-entries")).status_code == 200
    assert not KpiEntry.objects.exists()


def test_the_goal_list_does_not_query_more_for_more_goals(shop, django_assert_max_num_queries):
    _, client, product = shop

    def count():
        with django_assert_max_num_queries(16) as seen:
            assert client.get(url(product, "/goals")).status_code == 200
        return len(seen.captured_queries)

    for kpi in ("manual", "published_posts", "tracked_clicks"):
        make_goal(product, kpi=kpi)
    few = count()
    for _ in range(6):
        make_goal(product)

    assert count() == few
