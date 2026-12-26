from datetime import timedelta

import pytest
import time_machine
from django.utils import timezone

from apps.audit.models import Action, AuditEvent
from apps.notifications.models import Notification
from apps.workspaces.models import Invitation, Membership
from tests.helpers import (
    add_member,
    assert_error,
    client_for,
    make_product,
    make_user,
    make_workspace,
    token_in,
)

pytestmark = pytest.mark.django_db

EMAIL = "jordan@example.com"
ACCEPT = "/api/v1/invitations/accept"


@pytest.fixture
def setup(deliver):
    owner = make_user(name="Alex Rivera")
    workspace = make_workspace(owner)
    product = make_product(workspace)
    client = client_for(owner)
    url = f"/api/v1/workspaces/{workspace.pk}/invitations"

    def invite(email=EMAIL, **body):
        with deliver():
            return client.post(url, {"email": email, "role": "editor", **body})

    class Setup:
        pass

    result = Setup()
    result.owner, result.workspace, result.product = owner, workspace, product
    result.client, result.url, result.invite = client, url, invite
    return result


def test_invite_and_accept_by_token(setup, mailoutbox):
    response = setup.invite(" Jordan@Example.com", product_ids=[str(setup.product.pk)])
    assert response.status_code == 201
    body = response.json()
    assert (body["email"], body["status"]) == (EMAIL, "pending")
    assert "token" not in response.content.decode()
    (message,) = mailoutbox
    assert "Alex Rivera invited you" in message.body and "Acme" in message.body
    assert "/invitations/accept#token=" in message.body
    token = token_in(message)
    assert token not in Invitation.objects.get().token_hash

    jordan = client_for(make_user(EMAIL, name="Jordan"))
    accepted = jordan.post(ACCEPT, {"token": token})
    assert accepted.status_code == 200
    assert accepted.json()["membership"]["role"] == "editor"
    membership = Membership.objects.get(user__email=EMAIL)
    assert list(membership.accesses.values_list("product", flat=True)) == [setup.product.pk]
    assert_error(jordan.post(ACCEPT, {"token": token}), 409, "invitation_not_pending")
    assert AuditEvent.objects.filter(action=Action.MEMBER_JOINED).count() == 1
    note = Notification.objects.get()
    assert note.recipient == setup.owner and "Jordan joined" in note.body


def test_accept_needs_the_invited_verified_email(setup, mailoutbox):
    setup.invite()
    token = token_in(mailoutbox[0])
    invitation = Invitation.objects.get()
    by_id = f"/api/v1/invitations/{invitation.pk}/accept"

    assert_error(client_for().post(ACCEPT, {"token": token}), 401, "not_authenticated")
    other = client_for(make_user("other@example.com"))
    assert_error(other.post(ACCEPT, {"token": token}), 403, "invitation_email_mismatch")
    assert_error(other.post(by_id), 404, "not_found")
    assert other.get("/api/v1/invitations").json()["results"] == []

    jordan_user = make_user(EMAIL, verified=False)
    jordan = client_for(jordan_user)
    assert_error(jordan.post(ACCEPT, {"token": token}), 403, "email_not_verified")
    assert_error(jordan.post(by_id), 403, "email_not_verified")
    assert Membership.objects.count() == 1
    assert_error(jordan.post(ACCEPT, {"token": "nonsense"}), 403, "email_not_verified")


def test_accept_from_the_list(setup):
    setup.invite(product_ids=[str(setup.product.pk)])
    jordan = client_for(make_user(EMAIL))
    (item,) = jordan.get("/api/v1/invitations").json()["results"]
    assert item["workspace"]["name"] == "Acme" and item["invited_by"] == "Alex Rivera"
    assert [p["name"] for p in item["products"]] == ["LaunchKit"]
    assert jordan.post(f"/api/v1/invitations/{item['id']}/accept").status_code == 200
    assert jordan.get("/api/v1/invitations").json()["results"] == []


def test_wrong_token(setup):
    client = client_for(make_user(EMAIL))
    assert_error(client.post(ACCEPT, {"token": "nonsense"}), 400, "invalid_token")


def test_conflicts(setup):
    add_member(setup.workspace, "in@example.com", "viewer")
    assert_error(setup.invite("in@example.com"), 409, "already_member")
    assert setup.invite().status_code == 201
    assert_error(setup.invite(), 409, "invitation_pending")


def test_expiry_shows_without_a_job(setup, mailoutbox):
    setup.invite()
    token = token_in(mailoutbox[0])
    user = make_user(EMAIL)
    later = timezone.now() + timedelta(days=7, seconds=1)
    with time_machine.travel(later):
        owner = client_for(setup.owner)
        (row,) = owner.get(setup.url).json()["results"]
        assert row["status"] == "expired"
        assert len(owner.get(f"{setup.url}?status=expired").json()["results"]) == 1
        assert owner.get(f"{setup.url}?status=pending").json()["results"] == []
        invitee = client_for(make_user("x@example.com"))
        assert invitee.get("/api/v1/invitations").json()["results"] == []
        jordan = client_for(user)
        assert_error(jordan.post(ACCEPT, {"token": token}), 409, "invitation_expired")
        # A new invitation for the same address may replace the expired one.
        assert owner.post(setup.url, {"email": EMAIL, "role": "viewer"}).status_code == 201
    assert Invitation.objects.filter(status="expired").count() == 1


def test_resend_invalidates_the_old_link(setup, mailoutbox, deliver):
    invitation_id = setup.invite().json()["id"]
    old = token_in(mailoutbox[0])
    with deliver():
        response = setup.client.post(f"{setup.url}/{invitation_id}/resend")
    assert response.status_code == 200
    new = token_in(mailoutbox[1])
    jordan = client_for(make_user(EMAIL))
    assert_error(jordan.post(ACCEPT, {"token": old}), 400, "invalid_token")
    assert jordan.post(ACCEPT, {"token": new}).status_code == 200
    assert_error(
        setup.client.post(f"{setup.url}/{invitation_id}/resend"), 409, "invitation_not_pending"
    )


def test_revoke(setup, mailoutbox):
    invitation_id = setup.invite().json()["id"]
    url = f"{setup.url}/{invitation_id}/revoke"
    assert setup.client.post(url).json()["status"] == "revoked"
    jordan = client_for(make_user(EMAIL))
    response = jordan.post(ACCEPT, {"token": token_in(mailoutbox[0])})
    assert_error(response, 409, "invitation_not_pending")
    assert_error(setup.client.post(url), 409, "invitation_not_pending")
    assert set(AuditEvent.objects.values_list("action", flat=True)) == {
        Action.MEMBER_INVITED,
        Action.INVITATION_REVOKED,
    }


def test_invitation_of_another_workspace_is_not_found(setup):
    invitation_id = setup.invite().json()["id"]
    stranger = make_user("stranger@example.com")
    foreign = make_workspace(stranger, "Foreign")
    base = f"/api/v1/workspaces/{foreign.pk}/invitations/{invitation_id}"
    for action in ("resend", "revoke"):
        assert_error(client_for(stranger).post(f"{base}/{action}"), 404, "not_found")


def test_limited_admin_cannot_resend_wider_access(setup):
    invitation_id = setup.invite(all_products=True).json()["id"]
    admin = add_member(setup.workspace, "lim@example.com", "admin", products=[setup.product])
    response = client_for(admin.user).post(f"{setup.url}/{invitation_id}/resend")
    assert_error(response, 403, "permission_denied")
