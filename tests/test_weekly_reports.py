"""The weekly snapshot: made once, kept as it was, and exported safely."""

import csv
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import time, timedelta

import pytest
from django.db import DatabaseError, connection, transaction

from apps.agent.models import AgentState
from apps.notifications.models import Notification
from apps.reports import weekly
from apps.reports.models import Goal, WeeklyReport
from apps.tasks import times
from tests.agent_helpers import url, world
from tests.helpers import add_member, client_for, make_product
from tests.report_helpers import at, born, publication, task

pytestmark = pytest.mark.django_db


@pytest.fixture
def shop():
    owner, client, product = world()
    born(product)
    return owner, client, product


def last_week(product):
    return weekly.last_finished_week(product)


def make(client, product, **body):
    return client.post(url(product, "/weekly-reports"), body)


def test_a_report_keeps_the_numbers_it_was_made_with(shop):
    _, client, product = shop
    week = last_week(product)
    task(product, "completed", scheduled_at=at(week + timedelta(days=1)))

    first = make(client, product)

    assert first.status_code == 201, first.content
    body = first.json()
    assert (body["week_start"], body["version"]) == (week.isoformat(), 1)
    assert {row["key"] for row in body["summary"]} >= {"completed_tasks", "tracked_clicks"}
    assert body["data"]["execution"]["tasks"]["planned"] == 1

    task(product, "planned", scheduled_at=at(week + timedelta(days=2)))
    second = make(client, product, week_start=week.isoformat()).json()

    assert second["version"] == 2 and second["data"]["execution"]["tasks"]["planned"] == 2
    kept = client.get(url(product, f"/weekly-reports/{body['id']}")).json()
    assert kept["data"] == body["data"]
    listed = client.get(url(product, "/weekly-reports")).json()["results"]
    assert [row["version"] for row in listed] == [2, 1]


def test_the_database_never_changes_a_report(shop):
    _, client, product = shop
    make(client, product)

    with pytest.raises(DatabaseError), transaction.atomic():
        WeeklyReport.objects.update(data={})


def test_partial_data_is_named(shop):
    _, client, product = shop
    # In the middle of last week, whatever day it is today.
    born(product, days_ago=(times.today(product) - last_week(product)).days - 3)

    body = make(client, product).json()

    assert {"key": "tracked_clicks", "reason": "no_tracking_domain"} in body["partial"]
    assert {"key": "published_posts", "reason": "partly_before_product"} in body["partial"]


@pytest.mark.parametrize("wrong", ["this week", "a tuesday", "before the product"])
def test_only_a_finished_week_of_the_product(shop, wrong):
    _, client, product = shop
    week = last_week(product)
    start = {
        "this week": week + timedelta(days=7),
        "a tuesday": week + timedelta(days=1),
        "before the product": week - timedelta(weeks=100),
    }[wrong]

    assert make(client, product, week_start=start.isoformat()).status_code == 400
    assert not WeeklyReport.objects.exists()


def test_the_tick_makes_what_is_missing_once(shop):
    _, _, product = shop
    archived = born(make_product(product.workspace, "Gone"))
    type(archived).objects.filter(pk=archived.pk).update(status="archived")

    assert weekly.make_due() == weekly.CATCH_UP  # what downtime left
    assert weekly.make_due() == 0

    reports = WeeklyReport.objects.all()
    assert {r.product_id for r in reports} == {product.pk}
    assert {r.created_by_name for r in reports} == {"Mavio"}
    assert max(r.week_start for r in reports) == last_week(product)
    assert Notification.objects.filter(title__contains="weekly report").count() == 1


def test_a_new_product_gets_only_weeks_it_lived_in(shop):
    _, _, product = shop
    born(product, days_ago=0)

    assert weekly.make_due() == 0


def test_a_paused_agent_and_no_budget_still_get_the_report(shop):
    _, client, product = shop
    assert client.post(url(product, "/agent/pause")).status_code == 200
    client.put(
        f"/api/v1/workspaces/{product.workspace_id}/budget",
        {"monthly_limit": "0", "product_limits": []},
        format="json",
    )

    assert weekly.make_due() == weekly.CATCH_UP


def test_one_products_failure_does_not_hold_the_others(shop, monkeypatch):
    _, _, product = shop
    other = born(make_product(product.workspace, "Other"))
    real = weekly.snapshot

    def broken(which, week):
        if which.pk == product.pk:
            raise RuntimeError("secret")
        return real(which, week)

    monkeypatch.setattr(weekly, "snapshot", broken)

    assert weekly.make_due() == weekly.CATCH_UP
    assert set(WeeklyReport.objects.values_list("product_id", flat=True)) == {other.pk}


@pytest.mark.django_db(transaction=True)
def test_two_workers_make_one_report(monkeypatch):
    from tests.test_agent_concurrency import hold

    _, _, product = world()
    born(product)
    hold(monkeypatch, weekly, "lock_product")

    def tick():
        try:
            return weekly.make_due()
        finally:
            connection.close()

    with ThreadPoolExecutor(2) as pool:
        made = [f.result() for f in (pool.submit(tick), pool.submit(tick))]

    assert WeeklyReport.objects.count() == weekly.CATCH_UP and sum(made) >= weekly.CATCH_UP
    assert WeeklyReport.objects.filter(version__gt=1).count() == 0


def read(response, delimiter=","):
    text = response.content.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text), delimiter=delimiter))


def test_the_export_is_safe_and_reads_as_written(shop):
    _, client, product = shop
    week = last_week(product)
    titles = ["=HYPERLINK(1)", "+1", "-2+3", "@SUM(A1)", " =cmd", "Gul — ўзбекча, «привет»"]
    for number, title in enumerate(titles):
        publication(product, at(week, number), title=title)
    Goal.objects.create(
        product=product,
        objective="other",
        objective_text="=EVIL()",
        kpi="manual",
        kpi_label="x",
        target=5,
        cadence="weekly",
        timeframe="ongoing",
    )
    made = make(client, product).json()
    path = url(product, f"/weekly-reports/{made['id']}/export.csv")

    response = client.get(path)

    assert response.status_code == 200 and response.content.startswith(b"\xef\xbb\xbf")
    assert "attachment" in response["Content-Disposition"]
    cells = [cell for row in read(response) for cell in row]
    assert not [c for c in cells if c.lstrip(" ").startswith(("=", "+", "@"))]
    assert {"'=HYPERLINK(1)", "'+1", "'-2+3", "'@SUM(A1)", "' =cmd"} <= set(cells)
    assert "Gul — ўзбекча, «привет»" in cells and "'=EVIL(): x" in cells
    assert "not configured" in cells and "unavailable" in cells
    by_semicolon = read(client.get(path, {"separator": "semicolon"}), ";")
    assert by_semicolon[0] == ["Product", product.name]


def test_who_reads_a_report_may_export_it_and_no_one_else(shop):
    _, client, product = shop
    made = make(client, product).json()
    path = url(product, f"/weekly-reports/{made['id']}/export.csv")
    viewer = client_for(add_member(product.workspace, "v@example.com", "viewer").user)
    stranger = world(role_email="s@example.com")[1]

    assert viewer.get(path).status_code == 200
    assert viewer.post(url(product, "/weekly-reports"), {}).status_code == 403
    assert stranger.get(path).status_code == 404


def test_the_week_of_a_report_is_the_products(shop):
    _, client, product = shop
    type(product).objects.filter(pk=product.pk).update(timezone="Pacific/Auckland")
    product.refresh_from_db()

    body = make(client, product).json()

    assert body["week_start"] == (times.monday(times.today(product)) - timedelta(7)).isoformat()


def test_a_report_is_made_with_a_bounded_number_of_queries(shop, django_assert_max_num_queries):
    _, _, product = shop
    week = last_week(product)

    def count():
        with django_assert_max_num_queries(45) as seen:
            weekly.snapshot(product, week)
        return len(seen.captured_queries)

    publication(product, at(week))
    task(product, "failed", scheduled_at=at(week))
    few = count()
    for number in range(8):
        publication(product, at(week, number))
        task(product, "failed", scheduled_at=at(week))

    assert count() == few


@pytest.mark.parametrize(
    "language, metric, unknown",
    [
        ("en-US", "Published posts", "not configured"),
        ("uz", "Eʼlon qilingan postlar", "sozlanmagan"),
        ("ru", "Опубликованные посты", "не настроено"),
    ],
)
def test_the_export_is_in_the_reader_s_language_and_local_time(shop, language, metric, unknown):
    owner, client, product = shop
    product.timezone = "Asia/Tashkent"
    product.save(update_fields=["timezone"])
    type(owner).objects.filter(pk=owner.pk).update(lang_id=language)
    week = last_week(product)
    publication(product, at(week + timedelta(days=1), 12))
    made = make(client, product).json()

    response = client.get(url(product, f"/weekly-reports/{made['id']}/export.csv"))

    text = response.content.decode("utf-8-sig")
    assert metric in text and unknown in text
    assert f"{week + timedelta(days=1)} 17:00" in text and "Asia/Tashkent" in text


@pytest.mark.parametrize("day, made_now", [("monday", True), ("sunday", False)])
def test_the_newest_week_waits_for_the_report_day(shop, day, made_now):
    _, _, product = shop
    # Sunday 23:59 has not come unless it is that very minute.
    at_time = time(0, 0) if made_now else time(23, 59)
    AgentState.objects.filter(product=product).update(report_day=day, report_time=at_time)

    weekly.make_due()

    weeks = set(WeeklyReport.objects.values_list("week_start", flat=True))
    assert (last_week(product) in weeks) is made_now
    assert last_week(product) - timedelta(days=7) in weeks
