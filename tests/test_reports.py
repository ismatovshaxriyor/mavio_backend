"""Reports: computed by code, unknown is never 0, days are the product's own."""

from datetime import UTC, date, datetime, timedelta

import pytest
from django.utils import timezone

from apps.products.models import Product
from apps.reports import figures, periods
from apps.tasks import times
from tests.agent_helpers import url, world
from tests.helpers import add_member, client_for, make_product
from tests.report_helpers import BASE, at, born, clicks, link, publication, task

pytestmark = pytest.mark.django_db


@pytest.fixture
def shop(settings):
    settings.TRACKING_BASE_URL = BASE
    owner, client, product = world()
    born(product)
    return owner, client, product


def report(client, product, name="overview", **query):
    response = client.get(url(product, f"/reports/{name}"), query)
    assert response.status_code == 200, response.content
    return response.json()


def metrics(data) -> dict:
    return {row["key"]: row for row in data["metrics"]}


def value(data, key):
    metric = metrics(data)[key]["current"]
    return metric["value"], metric["status"], metric["reason"]


def days_ago(product, number) -> date:
    return times.today(product) - timedelta(days=number)


def test_nothing_recorded_is_unknown_where_it_is_unknown(shop):
    _, client, product = shop

    data = report(client, product, compare=True)

    assert value(data, "published_posts") == (0, "measured", None)
    assert value(data, "tracked_clicks") == (None, "not_configured", "tracking_off")
    assert value(data, "completion_rate") == (None, "unavailable", "no_planned_tasks")
    assert value(data, "publishing_success_rate")[0] is None
    for key in ("views", "reactions", "sign_ups"):
        assert value(data, key) == (None, "unavailable", "not_supported")
    assert metrics(data)["published_posts"]["comparison"] == {
        "status": "comparison_unavailable",
        "absolute": None,
        "percent": None,
        "reason": "base_is_zero",
    }
    assert data["clicks_by_day"] == [] and data["definitions"]


def test_the_numbers_of_a_range_and_the_change(shop):
    _, client, product = shop
    a_link = link(product)
    for ago, number in ((10, 4), (3, 6), (2, 3)):
        clicks(a_link, days_ago(product, ago), number)
    publication(product, at(days_ago(product, 20)), links=[a_link])
    publication(product, at(days_ago(product, 3)))
    publication(product, at(days_ago(product, 2)), status="failed")
    publication(product, at(days_ago(product, 2)), status="uncertain")
    publication(product, at(days_ago(product, 1)), confirmed=False)
    task(product, "completed", scheduled_at=at(days_ago(product, 2)))
    task(product, "planned", deadline_at=at(days_ago(product, 1)))
    task(product, "cancelled", scheduled_at=at(days_ago(product, 1)))
    task(product, "completed")  # no date: in no range

    data = report(client, product, compare=True)

    assert value(data, "tracked_clicks") == (9, "measured", None)
    assert metrics(data)["tracked_clicks"]["comparison"]["percent"] == 125.0
    assert value(data, "published_posts")[0] == 1
    # What a person says was sent stands apart from what Telegram confirmed.
    assert value(data, "published_by_person") == (1, "manual", None)
    assert value(data, "publishing_success_rate")[0] == 50.0
    assert value(data, "planned_tasks")[0] == 2 and value(data, "completed_tasks")[0] == 1
    assert [d["clicks"] for d in data["clicks_by_day"]] == [0, 0, 0, 6, 3, 0, 0]


def test_before_tracking_and_before_the_product_nothing_is_known(shop):
    _, client, product = shop
    a_link = link(product)
    publication(product, at(days_ago(product, 3)), links=[a_link])
    clicks(a_link, days_ago(product, 2), 5)

    data = report(client, product, compare=True)

    assert value(data, "tracked_clicks") == (5, "measured", "partly_before_tracking")
    row = metrics(data)["tracked_clicks"]
    assert row["previous"]["value"] is None and row["previous"]["reason"] == "before_tracking"
    assert row["comparison"]["reason"] == "base_unknown"
    assert [d["clicks"] for d in data["clicks_by_day"]][:3] == [None, None, None]

    born(product, days_ago=2)
    data = report(client, product, compare=True)
    assert value(data, "published_posts")[2] == "partly_before_product"
    assert metrics(data)["published_posts"]["previous"]["reason"] == "before_product"


@pytest.mark.parametrize(
    ("current", "previous", "reason"),
    [
        ((5, None), (0, None), "base_is_zero"),
        ((5, None), (None, "x"), "base_unknown"),
        ((None, "x"), (5, None), "current_unknown"),
        ((5, "partly"), (5, None), "partly_known"),
    ],
)
def test_no_percentage_without_a_sound_base(current, previous, reason):
    def metric(pair):
        return {"value": pair[0], "reason": pair[1]}

    found = figures.compare(metric(current), metric(previous))

    assert (found["status"], found["percent"], found["reason"]) == (
        "comparison_unavailable",
        None,
        reason,
    )


@pytest.mark.parametrize(
    ("zone", "day", "hours"),
    [
        ("America/Los_Angeles", date(2026, 11, 1), 25),  # the clocks go back
        ("America/Los_Angeles", date(2026, 3, 8), 23),  # and forward
        ("Asia/Tashkent", date(2026, 11, 1), 24),
        ("America/Santiago", date(2026, 9, 6), 23),  # midnight itself is skipped
    ],
)
def test_a_day_is_the_products_own(shop, zone, day, hours):
    _, _, product = shop
    Product.objects.filter(pk=product.pk).update(timezone=zone)
    product.refresh_from_db()

    span = periods.period(product, day, day)

    assert span.end - span.start == timedelta(hours=hours)
    second = timedelta(seconds=1)
    for moment in (span.start, span.end - second):
        task(product, scheduled_at=moment)
    for moment in (span.start - second, span.end):
        task(product, scheduled_at=moment)
    assert figures.planned_tasks(product, span).count() == 2


@pytest.mark.parametrize(
    "query",
    [
        {"from": "2026-05-02", "to": "2026-05-01"},
        {"to": "2999-01-01"},
        {"from": "2001-01-01"},
        {"from": "nonsense"},
    ],
)
def test_a_range_that_makes_no_sense_is_refused(shop, query):
    _, client, product = shop
    assert client.get(url(product, "/reports/overview"), query).status_code == 400


def test_content_results_with_and_without_links(shop):
    _, client, product = shop
    a_link = link(product)
    publication(product, at(days_ago(product, 3)), title="With a link", links=[a_link])
    publication(product, at(days_ago(product, 2)), title="Without")
    clicks(a_link, days_ago(product, 2), 7)

    data = report(client, product, "content")

    first, second = data["posts"]
    assert (first["title"], first["clicks"]["value"], first["tracked"]) == ("With a link", 7, True)
    assert second["clicks"] == {
        "value": None,
        "status": "unavailable",
        "source": None,
        "reason": "no_tracked_link",
    }
    assert data["posts_with_tracked_links"] == data["posts_without_tracked_links"] == 1
    assert first["clicks_by_day"] == [{"day": days_ago(product, 2).isoformat(), "clicks": 7}]


def test_execution_names_what_is_stuck_and_only_what_is_stored(shop):
    owner, client, product = shop
    now = timezone.now()
    needed = task(product, "planned", title="First", scheduled_at=now + timedelta(days=2))
    blocked = task(product, "blocked", title="Second", deadline_at=now - timedelta(days=1))
    blocked.dependencies.create(depends_on=needed)
    task(product, "failed", title="Third", result_note="No access", scheduled_at=now)
    publication(product, now - timedelta(hours=1), status="uncertain", title="Lost")
    waiting = client.post(url(product, "/content"), {"title": "W", "body": "Waits"}).json()
    client.post(url(product, f"/content/{waiting['id']}/submit"), {"version": 1})

    first = report(client, product, "execution", to=times.today(product).isoformat())

    kinds = {(item["kind"], item["label"].split()[-1]) for item in first["bottlenecks"]}
    assert kinds == {
        ("task_blocked", "Second"),
        ("task_failed", "Third"),
        ("task_late", "Second"),
        ("task_late", "Third"),
        ("publication_problem", "Lost"),
    }
    reasons = {item["kind"]: item["reason"] for item in first["bottlenecks"]}
    assert reasons["task_blocked"] == f"waits for TSK-{needed.number}"
    assert reasons["task_failed"] == "No access"
    assert first["posts_waiting_for_approval"] == 1
    assert first["publications"]["uncertain"] == 1
    assert first["tasks"]["late"] == 2 and first["tasks"]["by_status"]["blocked"] == 1
    assert set(first["rules"]) >= {item["kind"] for item in first["bottlenecks"]}
    assert first["approval_wait_hours"]["value"] is None

    from apps.audit.models import AuditEvent  # an approval a day after it was asked for

    client.post(url(product, f"/content/{waiting['id']}/approve"), {"version": 1})
    assert AuditEvent.objects.filter(action="content.approved").count() == 1
    again = report(client, product, "execution")
    assert again["approval_wait_hours"]["status"] == "measured"


def test_a_post_waits_long_only_after_a_day(shop, monkeypatch):
    _, client, product = shop
    waiting = client.post(url(product, "/content"), {"title": "W", "body": "Waits"}).json()
    client.post(url(product, f"/content/{waiting['id']}/submit"), {"version": 1})
    assert report(client, product, "execution")["bottlenecks"] == []
    changed = client.post(url(product, "/content"), {"title": "C", "body": "Old"}).json()
    client.post(url(product, f"/content/{changed['id']}/submit"), {"version": 1})
    client.post(url(product, f"/content/{changed['id']}/versions"), {"version": 1, "body": "New"})
    assert report(client, product, "execution")["posts_waiting_for_approval"] == 1

    later = timezone.now() + timedelta(hours=25)
    monkeypatch.setattr(figures.timezone, "now", lambda: later)

    (found,) = report(client, product, "execution")["bottlenecks"]
    assert found["kind"] == "approval_waiting"


def test_the_workspace_shows_each_product_on_its_own(shop):
    owner, client, product = shop
    other = born(make_product(product.workspace, "Other"))
    Product.objects.filter(pk=other.pk).update(timezone="Asia/Tashkent")
    publication(product, at(days_ago(product, 2)))
    task(other, "completed", scheduled_at=at(days_ago(product, 2)))
    path = f"/api/v1/workspaces/{product.workspace_id}/performance"

    rows = {row["name"]: row for row in client.get(path).json()["results"]}

    assert rows[product.name]["published_posts"]["value"] == 1
    assert rows["Other"]["published_posts"]["value"] == 0
    assert rows["Other"]["completed_tasks"]["value"] == 1
    assert rows["Other"]["tracked_clicks"]["value"] is None
    member = add_member(product.workspace, "m@example.com", "viewer", products=[other])
    seen = client_for(member.user).get(path).json()["results"]
    assert [row["name"] for row in seen] == ["Other"]


def fill(product, many):
    a_link = link(product, slug=f"slug{many}xx")
    for number in range(many):
        day = days_ago(product, number % 6)
        publication(product, at(day), links=[a_link])
        publication(product, at(day), status="failed")
        task(product, "completed", scheduled_at=at(day))
        task(product, "failed", scheduled_at=at(day))
    clicks(a_link, days_ago(product, 1), many)


@pytest.mark.parametrize(
    ("path", "most"),
    [
        ("overview?compare=true", 17),
        ("content", 11),
        ("execution", 18),
        ("performance", 16),
    ],
)
def test_queries_do_not_grow_with_the_data(shop, django_assert_max_num_queries, path, most):
    _, client, product = shop
    target = (
        f"/api/v1/workspaces/{product.workspace_id}/performance"
        if path == "performance"
        else url(product, f"/reports/{path}")
    )
    fill(product, 2)

    def count():
        with django_assert_max_num_queries(most) as seen:
            assert client.get(target).status_code == 200
        return len(seen.captured_queries)

    few = count()
    fill(product, 9)
    if path == "performance":
        for number in range(5):
            born(make_product(product.workspace, f"P{number}"))
    assert count() == few


def test_datetimes_of_the_range_are_utc(shop):
    _, _, product = shop
    span = periods.chosen(product)
    assert span.start.tzinfo == UTC and span.days == 7
    assert isinstance(span.start, datetime)


def test_a_day_that_has_not_come_somewhere_is_left_out_there(shop):
    _, client, product = shop
    Product.objects.filter(pk=product.pk).update(timezone="Pacific/Pago_Pago")
    product.refresh_from_db()
    tomorrow = (times.today(product) + timedelta(days=1)).isoformat()
    path = f"/api/v1/workspaces/{product.workspace_id}/performance"

    (row,) = client.get(path, {"to": tomorrow}).json()["results"]

    assert row["period"]["to"] == times.today(product).isoformat()
