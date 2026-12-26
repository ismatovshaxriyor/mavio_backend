"""Product rule 5: a detected value never changes a confirmed fact."""

import pytest
from rest_framework.exceptions import ValidationError

from apps.audit.models import Action, AuditEvent
from apps.core.errors import APIError
from apps.intelligence.models import Fact, FactConflict
from apps.intelligence.services import propose_fact
from tests.helpers import assert_error, client_for, make_product, make_user, make_workspace
from tests.product_helpers import make_fact, make_source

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


def open_conflicts(client, base):
    return client.get(f"{base}/conflicts").json()["results"]


def test_a_new_value_waits_for_review(product):
    source = make_source(product)
    fact = propose_fact(product, "pricing", " $29 ", "source", source, "https://a.dev/pricing")
    assert (fact.status, fact.origin, fact.value) == ("needs_review", "source", "$29")
    assert fact.source == source and fact.evidence_url.endswith("/pricing")
    assert fact.confirmed_by is None


def test_an_unconfirmed_fact_is_updated(product):
    first = propose_fact(product, "pricing", "$29", "source")
    second = propose_fact(product, "pricing", "$39", "ai")
    assert second.pk == first.pk and second.value == "$39"
    assert (second.version, second.origin, second.status) == (2, "ai", "needs_review")
    assert propose_fact(product, "pricing", "$39", "ai").version == 2
    assert not FactConflict.objects.exists()


@pytest.mark.parametrize("value", ["$39", "$49"])
def test_a_confirmed_fact_is_never_changed(product, value):
    fact = make_fact(product, key="pricing", value="$29")
    before = Fact.objects.filter(pk=fact.pk).values().get()
    propose_fact(product, "pricing", value, "ai")
    assert Fact.objects.filter(pk=fact.pk).values().get() == before
    assert FactConflict.objects.get().detected_value == value


def test_one_open_conflict_follows_the_latest_value(product):
    make_fact(product, key="pricing", value="$29")
    propose_fact(product, "pricing", "$39", "source")
    conflict = FactConflict.objects.get()
    propose_fact(product, "pricing", "$39", "source")
    assert FactConflict.objects.get().detected_at == conflict.detected_at
    propose_fact(product, "pricing", "$49", "source")
    refreshed = FactConflict.objects.get()
    assert refreshed.pk == conflict.pk and refreshed.detected_value == "$49"


def test_the_same_value_opens_nothing(product):
    make_fact(product, key="pricing", value="$29  per month")
    propose_fact(product, "pricing", " $29 per month\n", "source")
    make_fact(product, key="key_features", value=["Sync", "Widget"])
    propose_fact(product, "key_features", ["Sync ", "Widget"], "source")
    assert not FactConflict.objects.exists()


def test_the_disagreeing_source_agreeing_again_closes_the_conflict(product):
    one, two = make_source(product), make_source(product)
    make_fact(product, key="pricing", value="$29")
    propose_fact(product, "pricing", "$39", "source", one)
    propose_fact(product, "pricing", "$29", "source", two)
    assert FactConflict.objects.count() == 1  # another source proves nothing about this one
    propose_fact(product, "pricing", "$29", "source", one)
    assert not FactConflict.objects.exists()


def test_a_source_returning_to_a_refused_value_drops_its_conflict(product, client, base):
    source = make_source(product)
    make_fact(product, key="pricing", value="$29", rejected_values=["$39"])
    propose_fact(product, "pricing", "$49", "source", source)
    propose_fact(product, "pricing", "$39", "source", source)
    assert open_conflicts(client, base) == []


def test_keep(product, client, base):
    fact = make_fact(product, key="pricing", value="$29")
    propose_fact(product, "pricing", "$39", "source")
    conflict = open_conflicts(client, base)[0]
    assert conflict["fact"]["value"] == "$29" and conflict["detected_value"] == "$39"
    url = f"{base}/conflicts/{conflict['id']}/resolve"
    response = client.post(url, {"resolution": "keep"})
    assert response.status_code == 200 and response.json()["resolution"] == "keep"
    fact.refresh_from_db()
    assert (fact.value, fact.version) == ("$29", 1)
    assert_error(client.post(url, {"resolution": "keep"}), 409, "conflict_resolved")
    assert_error(client.post(url, {"resolution": "accept", "version": 1}), 409, "conflict_resolved")
    assert open_conflicts(client, base) == []
    assert client.get(f"{base}/conflicts?status=resolved").json()["results"][0]["resolved_by"]
    # A refused value is not raised again; another one is.
    propose_fact(product, "pricing", " $39 ", "source")
    assert open_conflicts(client, base) == []
    propose_fact(product, "pricing", "$49", "source")
    assert len(open_conflicts(client, base)) == 1
    event = AuditEvent.objects.get(action=Action.CONFLICT_RESOLVED)
    assert event.metadata == {"fact": "pricing", "resolution": "keep"}


def test_accept(product, client, base):
    fact = make_fact(product, key="pricing", value="$29")
    source = make_source(product)
    propose_fact(product, "pricing", "$39", "source", source, "https://a.dev")
    url = f"{base}/conflicts/{open_conflicts(client, base)[0]['id']}/resolve"
    assert_error(client.post(url, {"resolution": "accept"}), 400, "validation_error")
    assert_error(client.post(url, {"resolution": "accept", "version": 7}), 409, "version_conflict")
    assert client.post(url, {"resolution": "accept", "version": 1}).status_code == 200
    fact.refresh_from_db()
    assert (fact.value, fact.version, fact.status, fact.origin) == ("$39", 2, "confirmed", "source")
    assert fact.source == source and fact.confirmed_by is not None
    # The value the person replaced is not offered back.
    propose_fact(product, "pricing", "$29", "source")
    assert open_conflicts(client, base) == []


def test_a_persons_edit(product, client, base):
    source = make_source(product)
    fact = propose_fact(product, "pricing", "$29", "ai", source, "https://a.dev")
    url = f"{base}/facts/{fact.pk}"
    assert_error(client.patch(url, {"value": "$30"}), 400, "validation_error")
    assert_error(client.patch(url, {"value": "$30", "version": 9}), 409, "version_conflict")
    body = client.patch(url, {"value": "$30", "version": 1}).json()
    assert (body["value"], body["origin"], body["status"], body["version"]) == (
        "$30", "user", "confirmed", 2,
    )  # fmt: skip
    assert body["source"] is None and body["evidence_url"] == ""
    assert_error(client.patch(url, {"value": "$31", "version": 1}), 409, "version_conflict")
    # The detected value the edit replaced raises nothing.
    propose_fact(product, "pricing", "$29", "ai")
    assert open_conflicts(client, base) == []


def test_editing_to_the_detected_value_closes_the_conflict(product, client, base):
    fact = make_fact(product, key="pricing", value="$29")
    propose_fact(product, "pricing", "$39", "source")
    client.patch(f"{base}/facts/{fact.pk}", {"value": "$39", "version": 1})
    assert open_conflicts(client, base) == []


def test_confirm(product, client, base):
    fact = propose_fact(product, "pricing", "$29", "ai")
    url = f"{base}/facts/{fact.pk}/confirm"
    propose_fact(product, "pricing", "$39", "ai")  # changed after the person looked
    assert_error(client.post(url, {"version": 1}), 409, "version_conflict")
    assert client.post(url, {"version": 2}).json()["status"] == "confirmed"
    assert client.post(url, {"version": 2}).status_code == 200
    assert AuditEvent.objects.filter(action=Action.FACT_CONFIRMED).count() == 1


def test_crud(product, client, base):
    url = f"{base}/facts"
    created = client.post(url, {"key": "key_features", "value": ["Sync"]})
    assert created.status_code == 201
    assert created.json()["label"] == "Key features" and created.json()["origin"] == "user"
    assert_error(client.post(url, {"key": "key_features", "value": ["x"]}), 409, "fact_exists")
    for label in ("Uptime", "Support"):
        assert client.post(url, {"key": "other", "label": label, "value": "x"}).status_code == 201
    assert len(client.get(f"{url}?key=other").json()["results"]) == 2
    assert client.get(f"{url}?status=needs_review").json()["results"] == []
    assert client.delete(f"{url}/{created.json()['id']}").status_code == 204
    assert client.get(f"{url}/{created.json()['id']}").status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"key": "pricing"},
        {"key": "pricing", "value": ""},
        {"key": "pricing", "value": ["a"]},
        {"key": "pricing", "value": "x" * 5001},
        {"key": "pricing", "value": 5},
        {"key": "key_features", "value": "Sync"},
        {"key": "key_features", "value": []},
        {"key": "key_features", "value": ["x"] * 51},
        {"key": "key_features", "value": [{"a": 1}]},
        {"key": "nonsense", "value": "x"},
        {"key": "pricing", "value": "a\u0000b"},
    ],
)
def test_validation(client, base, body):
    assert_error(client.post(f"{base}/facts", body), 400, "validation_error")


def test_propose_fact_checks_its_input(product):
    with pytest.raises(ValidationError):
        propose_fact(product, "nonsense", "x", "ai")
    with pytest.raises(ValidationError):
        propose_fact(product, "other", "x", "ai")
    with pytest.raises(ValueError):
        propose_fact(product, "pricing", "x", "user")
    other = make_product(product.workspace, "Other")
    with pytest.raises(ValueError):
        propose_fact(product, "pricing", "x", "ai", make_source(other))
    product.status = "archived"
    product.save()
    with pytest.raises(APIError) as error:
        propose_fact(product, "pricing", "x", "ai")
    assert error.value.code == "product_archived"
    assert not Fact.objects.exists()


def test_the_list_has_a_fixed_query_count(product, client, base, django_assert_num_queries):
    source = make_source(product)
    make_fact(product, key="other", source=source)
    client.get(f"{base}/facts")
    with django_assert_num_queries(6) as captured:
        client.get(f"{base}/facts")
    queries = len(captured)
    for _ in range(10):
        make_fact(product, key="other", source=make_source(product))
    with django_assert_num_queries(queries):
        client.get(f"{base}/facts")
