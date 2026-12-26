import pytest

from apps.audit.models import Action, AuditEvent
from tests.helpers import assert_error, client_for, make_user, make_workspace
from tests.product_helpers import GOAL

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup():
    owner = make_user()
    workspace = make_workspace(owner)
    client = client_for(owner)
    url = f"/api/v1/workspaces/{workspace.pk}/products"
    pk = client.post(url, {"name": "LaunchKit"}).json()["id"]
    return client, f"/api/v1/products/{pk}"


def missing(client, base):
    steps = client.get(f"{base}/onboarding").json()["steps"]
    return {s["step"]: s["missing"] for s in steps if not s["met"]}


def test_manual_onboarding_from_start_to_finish(setup):
    client, base = setup
    state = client.get(f"{base}/onboarding").json()
    assert (state["mode"], state["current_step"], state["completed_at"]) == ("manual", 1, None)
    assert [s["step"] for s in state["steps"]] == [1, 2, 3, 4, 5, 6, 7]
    assert missing(client, base) == {
        1: ["category", "description", "business_model"],
        3: ["product_summary", "value_proposition"],
        4: ["primary_audience"],
        5: ["goal"],
        6: ["tone"],
        7: [
            "category", "description", "business_model", "product_summary",
            "value_proposition", "primary_audience", "goal", "tone",
        ],
    }  # fmt: skip
    error = assert_error(client.post(f"{base}/onboarding/finish"), 409, "onboarding_incomplete")
    assert [item["step"] for item in error["details"]["missing"]] == [1, 3, 4, 5, 6]

    client.patch(
        base,
        {"category": "Tools", "description": "A toolkit", "business_model": "b2c_subscription"},
    )
    client.post(f"{base}/facts", {"key": "product_summary", "value": "A toolkit"})
    client.post(f"{base}/facts", {"key": "value_proposition", "value": "Ship faster"})
    client.post(f"{base}/audiences", {"kind": "primary", "name": "Founders"})
    assert client.post(f"{base}/goals", GOAL).json()["is_primary"] is True
    client.put(f"{base}/brand", {"tone": "clear_technical"})
    assert client.patch(f"{base}/onboarding", {"current_step": 7}).json()["current_step"] == 7
    assert missing(client, base) == {}

    first = client.post(f"{base}/onboarding/finish")
    assert first.status_code == 200 and first.json()["completed_at"]
    second = client.post(f"{base}/onboarding/finish")
    assert second.json()["completed_at"] == first.json()["completed_at"]
    assert AuditEvent.objects.filter(action=Action.ONBOARDING_FINISHED).count() == 1
    assert client.get(base).json()["onboarding_completed"] is True


def test_a_website_is_enough_for_the_first_step(setup):
    client, base = setup
    client.patch(f"{base}/onboarding", {"mode": "website"})
    assert missing(client, base)[1] == ["website_url"]
    client.patch(base, {"website_url": "https://launchkit.dev"})
    assert 1 not in missing(client, base)


def test_a_detected_fact_does_not_count_until_confirmed(setup):
    from apps.intelligence.services import propose_fact
    from apps.products.models import Product

    client, base = setup
    product = Product.objects.get()
    propose_fact(product, "product_summary", "Detected", "source")
    assert "product_summary" in missing(client, base)[3]
    fact = client.get(f"{base}/facts").json()["results"][0]
    client.post(f"{base}/facts/{fact['id']}/confirm", {"version": fact["version"]})
    assert missing(client, base)[3] == ["value_proposition"]


@pytest.mark.parametrize("body", [{"current_step": 0}, {"current_step": 8}, {"mode": "x"}])
def test_validation(setup, body):
    client, base = setup
    assert_error(client.patch(f"{base}/onboarding", body), 400, "validation_error")
