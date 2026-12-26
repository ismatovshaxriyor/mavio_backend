from datetime import timedelta

import pytest
import time_machine
from django.utils import timezone

from apps.core.models import IdempotencyRecord
from apps.workspaces.models import Invitation, Workspace
from tests.helpers import assert_error, client_for, make_user, make_workspace

pytestmark = pytest.mark.django_db

URL = "/api/v1/workspaces"


def create(client, name="Acme", key="key-1"):
    return client.post(URL, {"name": name}, HTTP_IDEMPOTENCY_KEY=key)


def test_a_repeat_returns_the_first_answer():
    client = client_for(make_user())
    first, second = create(client), create(client)
    assert (first.status_code, first.json()) == (second.status_code, second.json())
    assert Workspace.objects.count() == 1
    assert_error(create(client, "Other"), 409, "idempotency_conflict")


def test_keys_are_per_user_and_without_a_key_nothing_is_stored():
    create(client_for(make_user("a@example.com")))
    create(client_for(make_user("b@example.com")))
    client_for(make_user("c@example.com")).post(URL, {"name": "Acme"})
    assert Workspace.objects.count() == 3 and IdempotencyRecord.objects.count() == 2


def test_keys_are_per_endpoint(deliver, mailoutbox):
    owner = make_user()
    client = client_for(owner)
    workspaces = [make_workspace(owner), make_workspace(make_user("o2@example.com"), "Two")]
    workspaces[1].memberships.create(user=owner, role="admin", all_products=True)
    body = {"email": "j@example.com", "role": "viewer"}
    for workspace in workspaces:
        url = f"{URL}/{workspace.pk}/invitations"
        for _ in range(2):
            with deliver():
                response = client.post(url, body, HTTP_IDEMPOTENCY_KEY="same")
            assert response.status_code == 201
    assert Invitation.objects.count() == 2
    assert len(mailoutbox) == 2, "a replay sends nothing"


def test_a_replay_is_refused_after_access_is_lost():
    owner = make_user()
    workspace = make_workspace(make_user("o@example.com"))
    membership = workspace.memberships.create(user=owner, role="admin", all_products=True)
    client = client_for(owner)
    url = f"{URL}/{workspace.pk}/invitations"
    body = {"email": "j@example.com", "role": "viewer"}
    assert client.post(url, body, HTTP_IDEMPOTENCY_KEY="k").status_code == 201
    membership.delete()
    assert client.post(url, body, HTTP_IDEMPOTENCY_KEY="k").status_code == 404


def test_failures_are_not_stored():
    client = client_for(make_user())
    assert create(client, name="").status_code == 400
    assert not IdempotencyRecord.objects.exists()
    assert create(client).status_code == 201


def test_keys_expire_after_a_day():
    user = make_user()
    create(client_for(user))
    with time_machine.travel(timezone.now() + timedelta(hours=24, seconds=1)):
        assert create(client_for(user), "Other").status_code == 201
    assert Workspace.objects.count() == 2


@pytest.mark.parametrize("key", ["", "x" * 201])
def test_bad_keys(key):
    assert_error(create(client_for(make_user()), key=key), 400, "validation_error")
