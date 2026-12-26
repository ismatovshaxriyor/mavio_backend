"""The two home screens: the modules' own numbers, what waits, and a fixed number of queries."""

from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.integrations.models import TelegramConnection
from apps.tasks import times
from tests.agent_helpers import url, world
from tests.helpers import add_member, client_for, make_product, make_user, make_workspace
from tests.report_helpers import at, born, publication, task

pytestmark = pytest.mark.django_db


@pytest.fixture
def shop():
    owner, client, product = world()
    born(product)
    return owner, client, product


def home(client, product):
    response = client.get(url(product, "/overview"))
    assert response.status_code == 200, response.content
    return response.json()


def workspace_home(client, workspace):
    response = client.get(f"/api/v1/workspaces/{workspace.pk}/overview")
    assert response.status_code == 200, response.content
    return response.json()


def busy(product, number=1):
    """Something of everything that waits."""
    today = times.today(product)
    for offset in range(number):
        task(product, "failed", scheduled_at=at(today), result_note="No answer")
        task(product, "waiting_for_approval", scheduled_at=at(today + timedelta(days=1)))
        for status in ("failed", "uncertain", "overdue"):
            publication(product, at(today, offset % 20), status=status)


def test_a_new_workspace_shows_what_is_still_to_do():
    owner = make_user()
    workspace = make_workspace(owner)

    body = workspace_home(client_for(owner), workspace)

    assert [step["done"] for step in body["setup"]] == [False] * 4
    assert body["totals"]["products"] == 0 and body["products"] == []
    assert body["attention"] == {
        "total": 0,
        "counts": body["attention"]["counts"],
        "items": [],
    }


def test_every_number_is_the_one_its_module_gives(shop):
    _, client, product = shop
    busy(product, 2)
    publication(product, at(times.today(product), 0))

    body = home(client, product)

    agent = client.get(url(product, "/agent")).json()
    assert body["agent"]["metrics"] == agent["metrics"]
    report = client.get(url(product, "/reports/overview?compare=true")).json()
    assert body["results"]["metrics"] == report["metrics"]
    counts = body["attention"]["counts"]
    approvals = sum(value for kind, value in counts.items() if kind.endswith("_approval"))
    assert approvals == agent["metrics"]["waiting_for_approval"]["value"] > 0
    health = client.get(f"/api/v1/workspaces/{product.workspace_id}/integration-health").json()[
        "products"
    ][0]
    stuck = sum(value for kind, value in counts.items() if kind.startswith("publication_"))
    assert stuck == health["posts_needing_attention"] == 6
    assert body["telegram"]["status"] == health["telegram_status"]

    workspace = workspace_home(client, product.workspace)
    [row] = workspace["products"]
    [result] = client.get(f"/api/v1/workspaces/{product.workspace_id}/performance").json()[
        "results"
    ]
    for name, metric in row["results"].items():
        assert metric == result[name]
    assert row["execution_problems"] == result["execution_problems"]
    [listed] = client.get(f"/api/v1/workspaces/{product.workspace_id}/products").json()["results"]
    assert listed["pending_approvals"] == row["pending_approvals"]["value"] == approvals
    assert listed["telegram_status"] == row["telegram_status"]


def test_the_most_pressing_comes_first_and_the_list_is_bounded(shop):
    _, client, product = shop
    busy(product, 4)

    waiting = home(client, product)["attention"]

    assert len(waiting["items"]) == 10 < waiting["total"]
    assert waiting["items"][0]["kind"] == "publication_uncertain"


def test_paused_failed_and_broken_are_shown(shop):
    _, client, product = shop
    client.post(url(product, "/agent/pause"))
    TelegramConnection.objects.create(
        product=product, status="auth_failed", bot_id=1, failure_code="unauthorized"
    )

    body = home(client, product)
    workspace = workspace_home(client, product.workspace)

    assert body["agent"]["state"]["status"] == "paused"
    assert workspace["totals"]["agents_paused"] == 1
    assert body["telegram"]["connected"] is False
    [item] = body["attention"]["items"]
    assert (item["kind"], item["reason"]) == ("telegram_broken", "unauthorized")


def test_an_archived_product_asks_for_nothing(shop):
    _, client, product = shop
    busy(product)
    client.post(url(product, "/archive"))

    assert home(client, product)["attention"]["total"] == 0
    body = workspace_home(client, product.workspace)
    assert body["totals"] == {**body["totals"], "active": 0, "archived": 1}
    assert body["totals"]["pending_approvals"] == 0 and body["attention"]["total"] == 0


def test_only_the_member_s_products_are_counted(shop):
    owner, _, product = shop
    hidden = make_product(product.workspace)
    busy(hidden)
    member = add_member(product.workspace, "v@example.com", "viewer", products=[product])
    client = client_for(member.user)

    body = workspace_home(client, product.workspace)

    assert [row["product_id"] for row in body["products"]] == [str(product.pk)]
    assert body["attention"]["total"] == 0 and body["totals"]["products"] == 1
    assert client.get(url(hidden, "/overview")).status_code == 404


def queries(call) -> int:
    with CaptureQueriesContext(connection) as context:
        call()
    return len(context.captured_queries)


def test_the_queries_do_not_grow_with_products_or_rows(shop):
    _, client, product = shop
    busy(product)
    publication(product, at(times.today(product), 0))
    workspace = product.workspace
    calls = {
        "product": lambda: home(client, product),
        "workspace": lambda: workspace_home(client, workspace),
        "list": lambda: client.get(f"/api/v1/workspaces/{workspace.pk}/products"),
    }
    few = {name: queries(call) for name, call in calls.items()}

    busy(product, 5)
    for _ in range(4):
        other = make_product(workspace)
        born(other)
        busy(other, 2)

    # Never more: a list that is full already asks for fewer items.
    many = {name: queries(call) for name, call in calls.items()}
    assert all(many[name] <= few[name] for name in few), (few, many)
