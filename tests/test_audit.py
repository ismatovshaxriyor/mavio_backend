from datetime import timedelta

import pytest
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.audit.models import Action, ActorType, AuditEvent
from apps.audit.services import record
from apps.workspaces.models import Membership, Workspace
from tests.helpers import (
    add_member,
    assert_error,
    client_for,
    make_product,
    make_user,
    make_workspace,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def workspace():
    return make_workspace(make_user())


def log(workspace, actor=None, action=Action.WORKSPACE_UPDATED, **kwargs):
    return record(
        workspace,
        action,
        actor=actor,
        target=workspace,
        target_label=workspace.name,
        summary="s",
        **kwargs,
    )


@pytest.mark.parametrize(
    "change",
    [
        lambda event: AuditEvent.objects.filter(pk=event.pk).update(summary="forged"),
        lambda event: AuditEvent.objects.filter(pk=event.pk).update(actor=None, summary="x"),
        lambda event: AuditEvent.objects.filter(pk=event.pk).update(summary=event.summary),
        lambda event: AuditEvent.objects.filter(pk=event.pk).delete(),
    ],
)
def test_events_cannot_be_changed_or_deleted(workspace, change):
    event = log(workspace, make_user("actor@example.com"))
    with pytest.raises(DatabaseError, match="append-only"), transaction.atomic():
        change(event)
    assert AuditEvent.objects.get().summary == "s"


def test_the_actor_cannot_be_swapped(workspace):
    event = log(workspace, make_user("actor@example.com"))
    other = make_user("other@example.com")
    with pytest.raises(DatabaseError, match="append-only"), transaction.atomic():
        AuditEvent.objects.filter(pk=event.pk).update(actor=other)


def test_deleting_the_actor_or_product_keeps_the_event(workspace):
    actor = make_user("actor@example.com", name="Maya Lin")
    product = make_product(workspace)
    log(workspace, actor, product=product)
    actor.delete()
    product.delete()
    event = AuditEvent.objects.get()
    assert (event.actor, event.product, event.actor_label) == (None, None, "Maya Lin")
    connection.check_constraints()


def test_system_events(workspace):
    event = log(workspace, actor_type=ActorType.SYSTEM)
    assert event.actor is None and event.actor_label == "System"


@pytest.mark.parametrize(
    "metadata",
    [
        {"token": "a"},
        {"Password": "a"},
        {"client_secret": "a"},
        {"api_key": "a"},
        {"outer": [{"inner_token": "a"}]},
    ],
)
def test_secret_looking_metadata_is_refused(workspace, metadata):
    with pytest.raises(ValueError, match="secrets"):
        log(workspace, metadata=metadata)
    assert not AuditEvent.objects.exists()


def failing(*args, **kwargs):
    raise DatabaseError("audit is down")


def test_a_failed_audit_rolls_the_action_back(monkeypatch):
    owner = make_user()
    client = client_for(owner, raise_request_exception=False)
    workspace = make_workspace(owner)
    member = add_member(workspace, "m@example.com", "editor")
    monkeypatch.setattr(AuditEvent.objects, "create", failing)
    url = f"/api/v1/workspaces/{workspace.pk}"

    assert client.post("/api/v1/workspaces", {"name": "Ghost"}).status_code == 500
    assert client.patch(url, {"name": "Changed"}).status_code == 500
    assert client.delete(f"{url}/members/{member.pk}").status_code == 500
    assert client.patch(f"{url}/members/{member.pk}", {"role": "viewer"}).status_code == 500
    body = {"email": "j@example.com", "role": "viewer"}
    assert client.post(f"{url}/invitations", body).status_code == 500

    assert list(Workspace.objects.values_list("name", flat=True)) == ["Acme"]
    assert Membership.objects.get(pk=member.pk).role == "editor"
    assert not workspace.invitations.exists()


def test_filters_and_pages(workspace):
    owner = workspace.memberships.get().user
    product = make_product(workspace)
    log(workspace, owner, Action.WORKSPACE_CREATED)
    log(workspace, owner, product=product)
    log(workspace, actor_type=ActorType.SYSTEM)
    client = client_for(owner)
    url = f"/api/v1/workspaces/{workspace.pk}/audit"

    def found(**params):
        return len(client.get(url, params).json()["results"])

    assert found() == 3
    assert found(actor_type="system") == 1
    assert found(action="workspace.created") == 1
    assert found(product=str(product.pk)) == 1
    now = timezone.now()
    assert found(**{"from": (now - timedelta(hours=1)).isoformat()}) == 3
    assert found(**{"to": (now - timedelta(hours=1)).isoformat()}) == 0
    assert found(**{"from": (now + timedelta(hours=1)).isoformat()}) == 0

    first = client.get(url, {"page_size": 2}).json()
    assert len(first["results"]) == 2 and first["next"]
    assert len(client.get(first["next"]).json()["results"]) == 1
    assert_error(client.get(url, {"action": "nope"}), 400, "validation_error")
    assert_error(client.get(url, {"from": "yesterday"}), 400, "validation_error")


def test_events_of_hidden_products_and_other_workspaces_stay_hidden(workspace):
    visible, hidden = make_product(workspace, "A"), make_product(workspace, "B")
    admin = add_member(workspace, "a@example.com", "admin", products=[visible])
    log(workspace, product=visible, actor_type=ActorType.SYSTEM)
    log(workspace, product=hidden, actor_type=ActorType.SYSTEM)
    log(make_workspace(make_user("x@example.com"), "Foreign"), actor_type=ActorType.SYSTEM)
    url = f"/api/v1/workspaces/{workspace.pk}/audit"
    results = client_for(admin.user).get(url).json()["results"]
    assert [r["product_id"] for r in results] == [str(visible.pk)]
