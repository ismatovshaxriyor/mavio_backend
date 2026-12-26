import pytest

from apps.accounts.models import User
from apps.audit.models import Action, AuditEvent
from apps.notifications.models import Notification
from apps.workspaces.access import get_product_or_404, require
from apps.workspaces.models import Membership, ProductAccess, Role, Workspace
from apps.workspaces.permissions import PERMISSIONS, has_permission
from tests.helpers import (
    PASSWORD,
    add_member,
    assert_error,
    client_for,
    make_product,
    make_user,
    make_workspace,
)

pytestmark = pytest.mark.django_db

ROLES = ["owner", "admin", "editor", "viewer"]


class Team:
    def __init__(self):
        self.owner = make_user()
        self.workspace = make_workspace(self.owner)
        self.kit = make_product(self.workspace, "LaunchKit")
        self.flow = make_product(self.workspace, "FlowDesk")
        self.members = {"owner": self.workspace.memberships.get()}
        for role in ROLES[1:]:
            self.members[role] = add_member(self.workspace, f"{role}@example.com", role)
        self.url = f"/api/v1/workspaces/{self.workspace.pk}"

    def client(self, role):
        return client_for(self.members[role].user)

    def member_url(self, role):
        return f"{self.url}/members/{self.members[role].pk}"


@pytest.fixture
def team():
    return Team()


def test_role_table():
    allowed = {name: [role for role in ROLES if has_permission(role, name)] for name in PERMISSIONS}
    managers = ["owner", "admin"]
    assert allowed == {
        "workspace.view": ROLES,
        "workspace.manage": managers,
        "members.manage": managers,
        "audit.view": managers,
        "content.edit": ["owner", "admin", "editor"],
        "content.approve": managers,
        "strategy.approve": managers,
        "integrations.manage": managers,
        "agent.pause": managers,
        "budget.manage": ["owner"],
        "product.manage": managers,
        "product.delete": ["owner"],
        "ownership.transfer": ["owner"],
    }


def test_create_and_list():
    user = make_user()
    client = client_for(user)
    response = client.post(
        "/api/v1/workspaces",
        {"name": "Acme", "default_language": "uz", "default_timezone": "Europe/Madrid"},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["membership"]["role"] == "owner" and body["membership"]["all_products"]
    assert body["owner"]["email"] == user.email
    assert "ownership.transfer" in body["membership"]["permissions"]
    make_workspace(make_user("other@example.com"), "Foreign")
    assert [w["name"] for w in client.get("/api/v1/workspaces").json()["results"]] == ["Acme"]
    assert AuditEvent.objects.get().action == Action.WORKSPACE_CREATED


def test_create_validation():
    client = client_for(make_user())
    response = client.post("/api/v1/workspaces", {"name": "", "default_timezone": "Mars/Base"})
    details = assert_error(response, 400, "validation_error")["details"]
    assert set(details) == {"name", "default_timezone"}


@pytest.mark.parametrize(("role", "status"), list(zip(ROLES, [200, 200, 403, 403], strict=True)))
def test_who_may_update_and_read_the_audit_log(team, role, status):
    client = team.client(role)
    assert client.get(team.url).status_code == 200
    assert client.patch(team.url, {"name": f"By {role}"}).status_code == status
    assert client.get(f"{team.url}/audit").status_code == status
    assert client.get(f"{team.url}/invitations").status_code == status
    assert client.get(f"{team.url}/members").status_code == 200


def test_unchanged_update_is_not_audited(team):
    team.client("owner").patch(team.url, {"name": "Acme"})
    assert not AuditEvent.objects.exists()


@pytest.mark.parametrize("role", ["editor", "viewer"])
def test_editors_and_viewers_manage_nobody(team, role):
    client = team.client(role)
    other = team.member_url("admin")
    assert_error(client.patch(other, {"role": "viewer"}), 403, "permission_denied")
    assert_error(client.delete(other), 403, "permission_denied")
    body = {"email": "x@example.com", "role": "viewer"}
    assert_error(client.post(f"{team.url}/invitations", body), 403, "permission_denied")


def test_change_role_and_access(team, deliver):
    client = team.client("admin")
    response = client.patch(
        team.member_url("editor"),
        {"role": "viewer", "all_products": False, "product_ids": [str(team.kit.pk)]},
    )
    assert response.status_code == 200
    assert response.json()["role"] == "viewer"
    assert response.json()["products"] == [{"id": str(team.kit.pk), "name": "LaunchKit"}]
    events = AuditEvent.objects.values_list("action", flat=True)
    assert set(events) == {Action.MEMBER_ROLE_CHANGED, Action.MEMBER_ACCESS_CHANGED}
    note = Notification.objects.get()
    assert note.recipient == team.members["editor"].user and note.category == "team"

    back = client.patch(team.member_url("editor"), {"all_products": True})
    assert back.status_code == 200 and back.json()["products"] == []
    assert not ProductAccess.objects.exists()


@pytest.mark.parametrize("role", ["owner", "admin"])
def test_nobody_changes_their_own_membership(team, role):
    client = team.client(role)
    mine = team.member_url(role)
    assert_error(client.patch(mine, {"role": "viewer"}), 403, "cannot_modify_self")
    assert_error(client.delete(mine), 403, "cannot_modify_self")


def test_the_owner_is_untouchable(team):
    admin = team.client("admin")
    owner = team.member_url("owner")
    assert_error(admin.patch(owner, {"role": "viewer"}), 403, "owner_protected")
    assert_error(admin.patch(owner, {"all_products": False}), 403, "owner_protected")
    assert_error(admin.delete(owner), 403, "owner_protected")
    response = admin.patch(team.member_url("editor"), {"role": "owner"})
    assert_error(response, 400, "validation_error")
    invite = admin.post(f"{team.url}/invitations", {"email": "x@example.com", "role": "owner"})
    assert_error(invite, 400, "validation_error")
    response = team.client("owner").post(f"{team.url}/leave")
    assert_error(response, 409, "owner_cannot_leave")


def test_database_allows_one_owner(team):
    from django.db import IntegrityError, transaction

    with pytest.raises(IntegrityError, match="workspaces_one_owner"), transaction.atomic():
        Membership.objects.filter(pk=team.members["admin"].pk).update(
            role=Role.OWNER, all_products=True
        )
    with pytest.raises(IntegrityError, match="owner_has_all_products"), transaction.atomic():
        Membership.objects.filter(pk=team.members["owner"].pk).update(all_products=False)


def test_remove_and_leave(team):
    viewer = team.client("viewer")
    editor = team.client("editor")
    assert team.client("admin").delete(team.member_url("viewer")).status_code == 204
    assert_error(viewer.get(team.url), 404, "not_found")
    assert editor.post(f"{team.url}/leave").status_code == 204
    assert_error(editor.get(team.url), 404, "not_found")
    assert set(AuditEvent.objects.values_list("action", flat=True)) == {
        Action.MEMBER_REMOVED,
        Action.MEMBER_LEFT,
    }


def test_member_of_another_workspace_is_not_found(team):
    stranger = make_user("stranger@example.com")
    foreign = make_workspace(stranger, "Foreign").memberships.get()
    url = f"{team.url}/members/{foreign.pk}"
    client = team.client("owner")
    assert_error(client.get(url), 404, "not_found")
    assert_error(client.patch(url, {"role": "viewer"}), 404, "not_found")
    assert_error(client.delete(url), 404, "not_found")


def test_products_of_another_workspace_are_unknown(team):
    stranger = make_user("stranger@example.com")
    foreign = make_product(make_workspace(stranger, "Foreign"))
    client = team.client("owner")
    body = {"all_products": False, "product_ids": [str(foreign.pk)]}
    response = client.patch(team.member_url("editor"), body)
    assert "product_ids" in assert_error(response, 400, "validation_error")["details"]
    response = client.post(
        f"{team.url}/invitations",
        {"email": "x@example.com", "role": "viewer", "product_ids": [str(foreign.pk)]},
    )
    assert_error(response, 400, "validation_error")
    assert not ProductAccess.objects.exists()


@pytest.fixture
def limited(team):
    """An admin who sees LaunchKit only."""
    membership = add_member(team.workspace, "limited@example.com", "admin", products=[team.kit])
    return client_for(membership.user)


def test_limited_admin_cannot_grant_what_they_lack(team, limited):
    editor = add_member(team.workspace, "e2@example.com", "editor", products=[])
    url = f"{team.url}/members/{editor.pk}"
    for body in (
        {"all_products": True},
        {"all_products": False, "product_ids": [str(team.flow.pk)]},
    ):
        assert limited.patch(url, body).status_code in (400, 403)
    invitations = f"{team.url}/invitations"
    all_of_them = {"email": "x@example.com", "role": "viewer", "all_products": True}
    assert_error(limited.post(invitations, all_of_them), 403, "permission_denied")
    hidden = {"email": "x@example.com", "role": "viewer", "product_ids": [str(team.flow.pk)]}
    assert_error(limited.post(invitations, hidden), 400, "validation_error")
    allowed = {"email": "x@example.com", "role": "admin", "product_ids": [str(team.kit.pk)]}
    assert limited.post(invitations, allowed).status_code == 201


def test_limited_admin_keeps_hidden_access_and_never_sees_it(team, limited):
    editor = add_member(team.workspace, "e2@example.com", "editor", products=[team.flow])
    url = f"{team.url}/members/{editor.pk}"
    assert limited.get(url).json()["products"] == []
    response = limited.patch(url, {"product_ids": [str(team.kit.pk)]})
    assert [p["name"] for p in response.json()["products"]] == ["LaunchKit"]
    assert set(editor.accesses.values_list("product", flat=True)) == {team.kit.pk, team.flow.pk}
    logged = limited.get(f"{team.url}/audit").json()["results"][0]
    assert logged["metadata"]["product_ids"] == [str(team.kit.pk)]
    # Raising the role would extend it to FlowDesk, which this admin cannot see.
    assert_error(limited.patch(url, {"role": "admin"}), 403, "permission_denied")
    assert limited.patch(url, {"role": "viewer"}).status_code == 200


def test_limited_admin_and_members_with_all_products(team, limited):
    url = team.member_url("viewer")
    body = {"all_products": False, "product_ids": []}
    assert_error(limited.patch(url, body), 403, "permission_denied")
    assert_error(limited.patch(url, {"role": "editor"}), 403, "permission_denied")


def transfer(team, role, target, password=PASSWORD):
    body = {"member_id": str(team.members[target].pk), "password": password}
    return team.client(role).post(f"{team.url}/transfer-ownership", body)


def test_transfer_ownership(team):
    assert_error(transfer(team, "admin", "editor"), 403, "permission_denied")
    assert_error(transfer(team, "owner", "editor", "wrong-password-1"), 400, "invalid_password")
    assert_error(transfer(team, "owner", "owner"), 400, "validation_error")
    response = transfer(team, "owner", "editor")
    assert response.status_code == 200
    assert response.json()["membership"]["role"] == "admin"
    assert response.json()["owner"]["email"] == "editor@example.com"
    owners = Membership.objects.filter(workspace=team.workspace, role=Role.OWNER)
    assert [(m.pk, m.all_products) for m in owners] == [(team.members["editor"].pk, True)]
    event = AuditEvent.objects.get()
    assert event.action == Action.OWNERSHIP_TRANSFERRED


def test_product_access_helpers(team):
    from django.http import Http404

    from apps.core.errors import APIError

    viewer = add_member(team.workspace, "v2@example.com", "viewer", products=[team.kit])
    product = get_product_or_404(viewer.user, team.kit.pk)
    require(product.membership, "workspace.view")
    with pytest.raises(APIError):
        require(product.membership, "content.edit")
    with pytest.raises(Http404):
        get_product_or_404(viewer.user, team.flow.pk)
    with pytest.raises(Http404):
        get_product_or_404(make_user("outsider@example.com"), team.kit.pk)
    assert get_product_or_404(team.owner, team.flow.pk) == team.flow


def test_a_user_with_memberships_cannot_be_deleted(team):
    from django.db.models import ProtectedError

    with pytest.raises(ProtectedError):
        User.objects.get(pk=team.owner.pk).delete()
    assert Workspace.objects.exists()
