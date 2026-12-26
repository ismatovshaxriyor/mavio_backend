"""Invitations of people who lose the right to invite, and the limits on invitation email."""

from datetime import UTC, datetime, timedelta

import pytest
import time_machine
from django.utils import timezone

from apps.audit.models import Action, AuditEvent
from apps.workspaces.models import Invitation, InvitationStatus
from tests.helpers import (
    PASSWORD,
    add_member,
    assert_error,
    client_for,
    make_user,
    make_workspace,
)

pytestmark = pytest.mark.django_db


class Setup:
    def __init__(self):
        self.owner = make_user()
        self.workspace = make_workspace(self.owner)
        self.admin = add_member(self.workspace, "admin@example.com", "admin")
        self.url = f"/api/v1/workspaces/{self.workspace.pk}"

    def invite(self, client, email, **headers):
        body = {"email": email, "role": "viewer"}
        return client.post(f"{self.url}/invitations", body, **headers)

    def statuses(self):
        return dict(Invitation.objects.values_list("email", "status"))


@pytest.fixture
def setup():
    return Setup()


def remove(setup):
    return client_for(setup.owner).delete(f"{setup.url}/members/{setup.admin.pk}")


def leave(setup):
    return client_for(setup.admin.user).post(f"{setup.url}/leave")


def demote(setup):
    body = {"role": "editor"}
    return client_for(setup.owner).patch(f"{setup.url}/members/{setup.admin.pk}", body)


@pytest.mark.parametrize("lose", [remove, leave, demote])
def test_losing_the_right_to_invite_revokes_pending_invitations(setup, lose):
    admin = client_for(setup.admin.user)
    assert setup.invite(admin, "theirs@example.com").status_code == 201
    assert setup.invite(client_for(setup.owner), "owners@example.com").status_code == 201
    foreign = make_workspace(make_user("o2@example.com"), "Foreign")
    elsewhere = Invitation.objects.create(
        workspace=foreign,
        email="elsewhere@example.com",
        role="viewer",
        token_hash="x" * 64,
        invited_by=setup.admin.user,
        expires_at=timezone.now() + timedelta(days=1),
    )
    assert lose(setup).status_code in (200, 204)
    assert setup.statuses() == {
        "theirs@example.com": "revoked",
        "owners@example.com": "pending",
        "elsewhere@example.com": "pending",
    }
    event = AuditEvent.objects.get(action=Action.INVITATION_REVOKED)
    assert event.target_label == "theirs@example.com" and event.workspace == setup.workspace
    elsewhere.refresh_from_db()
    assert elsewhere.status == InvitationStatus.PENDING


def test_ownership_transfer_keeps_the_old_owners_invitations(setup):
    owner = client_for(setup.owner)
    setup.invite(owner, "kept@example.com")
    body = {"member_id": str(setup.admin.pk), "password": PASSWORD}
    assert owner.post(f"{setup.url}/transfer-ownership", body).status_code == 200
    assert setup.statuses() == {"kept@example.com": "pending"}


def test_the_revocation_is_part_of_the_same_transaction(setup, monkeypatch):
    setup.invite(client_for(setup.admin.user), "theirs@example.com")
    original = AuditEvent.objects.create

    def fail_on_revocation(**fields):
        if fields["action"] == Action.INVITATION_REVOKED:
            raise RuntimeError("audit is down")
        return original(**fields)

    monkeypatch.setattr(AuditEvent.objects, "create", fail_on_revocation)
    client = client_for(setup.owner, raise_request_exception=False)
    assert client.delete(f"{setup.url}/members/{setup.admin.pk}").status_code == 500
    assert setup.workspace.memberships.filter(pk=setup.admin.pk).exists()
    assert setup.statuses() == {"theirs@example.com": "pending"}


@pytest.fixture
def frozen():
    with time_machine.travel(datetime(2027, 1, 1, 12, 0, tzinfo=UTC), tick=False) as traveller:
        yield traveller


def assert_throttled(response):
    assert_error(response, 429, "throttled")
    assert response["Retry-After"]


def test_twenty_invitation_emails_per_hour_per_sender(setup, frozen, deliver, mailoutbox):
    owner = client_for(setup.owner)
    with deliver():
        first = setup.invite(owner, "p0@example.com").json()["id"]
        for n in range(1, 19):
            assert setup.invite(owner, f"p{n}@example.com").status_code == 201
        assert owner.post(f"{setup.url}/invitations/{first}/resend").status_code == 200
    assert_throttled(setup.invite(owner, "late@example.com"))
    assert_throttled(owner.post(f"{setup.url}/invitations/{first}/resend"))
    assert len(mailoutbox) == 20
    assert "late@example.com" not in setup.statuses()
    admin = client_for(setup.admin.user)
    assert setup.invite(admin, "other-sender@example.com").status_code == 201
    frozen.shift(60 * 60)
    assert setup.invite(owner, "late@example.com").status_code == 201


def test_a_hundred_invitation_emails_per_day_per_workspace(setup, frozen):
    senders = [client_for(setup.owner)] + [
        client_for(add_member(setup.workspace, f"a{n}@example.com", "admin").user) for n in range(5)
    ]
    for n in range(100):
        assert setup.invite(senders[n // 20], f"p{n}@example.com").status_code == 201
    assert_throttled(setup.invite(senders[5], "late@example.com"))
    frozen.shift(24 * 60 * 60)
    assert setup.invite(client_for(setup.owner), "late@example.com").status_code == 201


def test_one_invitation_is_resent_three_times_per_hour(setup, frozen):
    owner = client_for(setup.owner)
    first = setup.invite(owner, "a@example.com").json()["id"]
    second = setup.invite(owner, "b@example.com").json()["id"]
    url = f"{setup.url}/invitations/{first}/resend"
    for _ in range(3):
        assert owner.post(url).status_code == 200
    assert_throttled(owner.post(url))
    assert_throttled(client_for(setup.admin.user).post(url))
    assert owner.post(f"{setup.url}/invitations/{second}/resend").status_code == 200


def test_refusals_and_replays_do_not_count(setup, frozen):
    owner = client_for(setup.owner)
    for _ in range(30):
        response = setup.invite(owner, "a@example.com", HTTP_IDEMPOTENCY_KEY="one")
        assert response.status_code == 201
    for _ in range(30):
        assert setup.invite(owner, "a@example.com").status_code == 409
    for n in range(19):
        assert setup.invite(owner, f"p{n}@example.com").status_code == 201
    assert_throttled(setup.invite(owner, "late@example.com"))
