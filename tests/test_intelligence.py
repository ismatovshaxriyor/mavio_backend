"""Audience, competitors, brand, goals and the overview."""

import pytest

from apps.audit.models import Action, AuditEvent
from apps.intelligence.services import propose_fact
from apps.reports.models import Goal
from tests.helpers import assert_error, client_for, make_product, make_user, make_workspace
from tests.product_helpers import GOAL, make_fact, make_source

pytestmark = pytest.mark.django_db


@pytest.fixture
def product():
    return make_product(make_workspace(make_user()))


@pytest.fixture
def client(product):
    return client_for(product.workspace.memberships.get().user)


@pytest.fixture
def base(product):
    return f"/api/v1/products/{product.pk}"


def test_audiences(client, base):
    url = f"{base}/audiences"
    primary = client.post(url, {"kind": "primary", "name": "Founders", "pain_points": ["Time"]})
    assert primary.status_code == 201
    assert (primary.json()["origin"], primary.json()["status"]) == ("user", "confirmed")
    assert_error(client.post(url, {"kind": "primary", "name": "x"}), 409, "primary_audience_exists")
    second = client.post(url, {"kind": "secondary", "name": "DevRel"}).json()
    assert_error(
        client.patch(f"{url}/{second['id']}", {"kind": "primary"}), 409, "primary_audience_exists"
    )
    client.patch(f"{url}/{primary.json()['id']}", {"kind": "secondary"})
    assert client.patch(f"{url}/{second['id']}", {"kind": "primary"}).status_code == 200
    assert client.delete(f"{url}/{second['id']}").status_code == 204
    assert len(client.get(url).json()["results"]) == 1
    for body in ({"kind": "primary"}, {"kind": "primary", "name": "x", "pain_points": ["a"] * 21}):
        assert_error(client.post(url, body), 400, "validation_error")


def test_competitors(client, base):
    url = f"{base}/competitors"
    created = client.post(url, {"name": "Beamer", "url": "https://getbeamer.com"})
    assert created.status_code == 201
    one = f"{url}/{created.json()['id']}"
    assert client.patch(one, {"difference": "Lighter"}).json()["difference"] == "Lighter"
    assert client.get(one).json()["name"] == "Beamer"
    assert client.delete(one).status_code == 204
    assert_error(client.post(url, {"name": "x", "url": "file:///etc"}), 400, "validation_error")


def test_brand(client, base):
    url = f"{base}/brand"
    assert client.get(url).json() == {"tone": "", "preferred_terms": [], "avoided_terms": []}
    body = {"tone": "playful", "preferred_terms": ["changelog"], "avoided_terms": ["synergy"]}
    assert client.put(url, body).json() == body
    client.put(url, body)
    assert AuditEvent.objects.filter(action=Action.BRAND_CHANGED).count() == 1
    assert client.put(url, {"tone": "playful"}).json()["preferred_terms"] == []
    assert_error(client.put(url, {"tone": "loud"}), 400, "validation_error")
    assert_error(client.put(url, {}), 400, "validation_error")


def test_goals(client, base):
    url = f"{base}/goals"
    first = client.post(url, GOAL).json()
    second = client.post(url, {**GOAL, "kpi": "manual", "kpi_label": "Trials"}).json()
    assert (first["is_primary"], second["is_primary"]) == (True, False)
    assert client.patch(f"{url}/{second['id']}", {"is_primary": True}).json()["is_primary"]
    assert list(Goal.objects.filter(is_primary=True).values_list("pk", flat=True)) == [
        Goal.objects.get(kpi="manual").pk
    ]
    changed = client.patch(f"{url}/{second['id']}", {"kpi": "published_posts"}).json()
    assert changed["kpi_label"] == ""
    assert client.delete(f"{url}/{first['id']}").status_code == 204
    assert len(client.get(url).json()["results"]) == 1
    assert AuditEvent.objects.filter(action=Action.GOAL_CHANGED).count() == 5


@pytest.mark.parametrize(
    "change",
    [
        {"objective": "other"},
        {"kpi": "manual"},
        {"kpi": "telegram_views"},
        {"target": 0},
        {"cadence": "daily"},
    ],
)
def test_goal_validation(client, base, change):
    assert_error(client.post(f"{base}/goals", {**GOAL, **change}), 400, "validation_error")


def test_overview(product, client, base, django_assert_num_queries):
    body = client.get(f"{base}/intelligence").json()
    assert body["checklist"]["completed"] == 0 and body["checklist"]["total"] == 10
    assert {item["state"] for item in body["checklist"]["items"]} == {"missing"}
    assert body["primary_goal"] is None

    old = make_source(product, type="page", status="outdated")
    make_fact(product)
    make_fact(product, key="pricing", value="$29", source=old)
    make_fact(product, key="differentiators")
    propose_fact(product, "differentiators", "New", "ai")
    propose_fact(product, "category", "Tools", "ai")
    client.post(f"{base}/goals", GOAL)
    with django_assert_num_queries(14):
        body = client.get(f"{base}/intelligence").json()
    states = {item["key"]: item["state"] for item in body["checklist"]["items"]}
    assert states["product_summary"] == "confirmed"
    assert states["pricing"] == "outdated"
    assert states["differentiators"] == "needs_review"
    assert states["category"] == "needs_review"
    assert states["value_proposition"] == "missing"
    assert body["checklist"]["completed"] == 1
    assert body["counts"]["facts_confirmed"] == 3 and body["counts"]["open_conflicts"] == 1
    assert body["counts"]["sources_by_status"]["outdated"] == 1
    assert body["primary_goal"]["target"] == 250
