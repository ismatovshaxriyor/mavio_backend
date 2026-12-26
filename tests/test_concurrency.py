"""Real threads, real transactions: each thread has its own database connection."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from django.db import connection
from django.utils import timezone

from apps.accounts import services as accounts
from apps.accounts.models import AccountToken, TokenPurpose
from apps.audit.models import Action, AuditEvent
from apps.core.errors import APIError
from apps.workspaces import services
from apps.workspaces.models import Invitation, Membership, Role, Workspace
from tests.helpers import (
    NEW_PASSWORD,
    PASSWORD,
    add_member,
    client_for,
    make_user,
    make_workspace,
    request_from,
)

pytestmark = pytest.mark.django_db(transaction=True)


def race(*calls):
    """Start all calls at once; return "ok" or the error code of each."""
    barrier = Barrier(len(calls))

    def run(call):
        try:
            barrier.wait(timeout=10)
            call()
            return "ok"
        except APIError as error:
            return error.code
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return sorted(pool.map(run, calls))


def test_a_token_is_consumed_once():
    user = make_user()
    raw = accounts.issue_token(user, TokenPurpose.RESET_PASSWORD)

    def reset():
        accounts.reset_password(request_from(), token=raw, password=NEW_PASSWORD)

    assert race(*[reset] * 6) == ["invalid_token"] * 5 + ["ok"]


def test_concurrent_issue_leaves_one_live_token():
    user = make_user()

    def issue():
        accounts.issue_token(user, TokenPurpose.RESET_PASSWORD)

    assert race(*[issue] * 6) == ["ok"] * 6
    assert AccountToken.objects.filter(used_at=None).count() == 1


def test_concurrent_ownership_transfers():
    owner = make_user()
    workspace = make_workspace(owner)
    targets = [add_member(workspace, f"m{n}@example.com", "editor") for n in range(2)]

    def transfer(target):
        return lambda: services.transfer_ownership(
            owner, workspace.pk, member_id=target.pk, password=PASSWORD, ip=None
        )

    assert race(*[transfer(t) for t in targets]) == ["ok", "permission_denied"]
    assert Membership.objects.filter(role=Role.OWNER).count() == 1
    assert AuditEvent.objects.filter(action=Action.OWNERSHIP_TRANSFERRED).count() == 1


@pytest.mark.parametrize("attempt", range(3))
def test_two_admins_cannot_demote_each_other(attempt):
    workspace = make_workspace(make_user())
    first = add_member(workspace, "a1@example.com", "admin")
    second = add_member(workspace, "a2@example.com", "admin")

    def demote(actor, target):
        return lambda: services.update_member(
            actor.user, workspace.pk, target.pk, ip=None, role="viewer"
        )

    result = race(demote(first, second), demote(second, first))
    assert result == ["ok", "permission_denied"]
    assert Membership.objects.filter(role=Role.ADMIN).count() == 1


def test_an_invitation_is_accepted_once():
    owner = make_user()
    workspace = make_workspace(owner)
    jordan = make_user("jordan@example.com")
    invitation = Invitation.objects.create(
        workspace=workspace,
        email=jordan.email,
        role="editor",
        token_hash="x" * 64,
        expires_at=timezone.now() + timedelta(days=1),
    )

    def accept():
        services.accept_invitation(jordan, invitation.pk, ip=None)

    assert race(*[accept] * 4) == ["invitation_not_pending"] * 3 + ["ok"]
    assert Membership.objects.filter(user=jordan).count() == 1


def test_concurrent_invitations_of_one_address():
    owner = make_user()
    workspace = make_workspace(owner)

    def invite():
        services.invite(owner, workspace.pk, ip=None, email="j@example.com", role="viewer")

    assert race(*[invite] * 4) == ["invitation_pending"] * 3 + ["ok"]


def test_concurrent_requests_with_one_idempotency_key_run_once():
    owner = make_user()
    clients = [client_for(owner) for _ in range(5)]
    answers = []

    def create(client):
        def call():
            response = client.post(
                "/api/v1/workspaces", {"name": "Acme"}, HTTP_IDEMPOTENCY_KEY="one"
            )
            answers.append((response.status_code, response.json()["id"]))

        return call

    assert race(*[create(c) for c in clients]) == ["ok"] * 5
    assert Workspace.objects.count() == 1
    assert len(set(answers)) == 1 and answers[0][0] == 201
