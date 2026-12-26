"""Real threads, real transactions: each thread has its own database connection."""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event

import pytest
from django.db import connection, transaction
from django.utils import timezone

from apps.accounts import services as accounts
from apps.accounts.models import AccountToken, TokenPurpose
from apps.audit.models import Action, AuditEvent
from apps.core.errors import APIError
from apps.intelligence import services as knowledge
from apps.intelligence import tasks
from apps.intelligence.models import Fact, FactConflict
from apps.products import services as products
from apps.workspaces import services
from apps.workspaces.models import Invitation, Membership, Role, Workspace
from tests.helpers import (
    NEW_PASSWORD,
    PASSWORD,
    add_member,
    client_for,
    make_product,
    make_user,
    make_workspace,
    request_from,
)
from tests.product_helpers import make_fact, make_source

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


def _product():
    owner = make_user()
    return owner, make_product(make_workspace(owner))


def _in_order(first, second):
    """Run `second` while the transaction of `first` is still open."""
    written = Event()

    def one():
        try:
            with transaction.atomic():
                first()
                written.set()
                time.sleep(0.5)
        finally:
            connection.close()

    def two():
        try:
            written.wait(timeout=10)
            second()
            return "ok"
        except APIError as error:
            return error.code
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        holder = pool.submit(one)
        outcome = pool.submit(two).result(timeout=20)
        holder.result(timeout=20)
    return outcome


def test_a_write_waits_for_an_archive_and_is_refused():
    owner, product = _product()
    outcome = _in_order(
        lambda: products.archive_product(owner, product.pk, ip=None),
        lambda: knowledge.create_fact(owner, product.pk, ip=None, key="pricing", value="x"),
    )
    assert outcome == "product_archived"
    assert not Fact.objects.exists()


def test_an_archive_waits_for_a_write():
    owner, product = _product()
    seen = []

    def archive():
        products.archive_product(owner, product.pk, ip=None)
        seen.append(Fact.objects.count())

    outcome = _in_order(
        lambda: knowledge.create_fact(owner, product.pk, ip=None, key="pricing", value="x"),
        archive,
    )
    assert outcome == "ok" and seen == [1]


def test_two_confirms_of_one_fact():
    owner, product = _product()
    fact = make_fact(product, status="needs_review")

    def confirm():
        knowledge.confirm_fact(owner, product.pk, fact.pk, ip=None, version=1)

    assert race(*[confirm] * 4) == ["ok"] * 4
    assert AuditEvent.objects.filter(action=Action.FACT_CONFIRMED).count() == 1


def test_two_resyncs(monkeypatch):
    monkeypatch.setattr(tasks.sync_source, "delay", lambda *args: None)
    owner, product = _product()
    source = make_source(product, type="page", url="https://a.test/")

    def resync():
        knowledge.resync_source(owner, product.pk, source.pk)

    assert race(*[resync] * 4) == ["ok"] + ["sync_in_progress"] * 3


@pytest.mark.parametrize("attempt", range(3))
def test_accepting_a_conflict_against_editing_the_fact(attempt):
    owner, product = _product()
    fact = make_fact(product, key="pricing", value="$29")
    knowledge.propose_fact(product, "pricing", "$39", "source")
    conflict = FactConflict.objects.get()

    def accept():
        knowledge.resolve_conflict(
            owner, product.pk, conflict.pk, ip=None, resolution="accept", version=1
        )

    def edit():
        knowledge.update_fact(owner, product.pk, fact.pk, ip=None, version=1, value="$49")

    assert race(accept, edit) == ["ok", "version_conflict"]
    fact.refresh_from_db()
    assert fact.version == 2 and fact.value in ("$39", "$49")


def test_concurrent_detections_make_one_fact_and_one_conflict():
    _, product = _product()

    def propose(value):
        return lambda: knowledge.propose_fact(product, "pricing", value, "ai")

    assert race(*[propose(f"${n}") for n in range(4)]) == ["ok"] * 4
    assert Fact.objects.count() == 1
    Fact.objects.update(status="confirmed", value="$100")
    assert race(*[propose(f"${n}") for n in range(4)]) == ["ok"] * 4
    assert FactConflict.objects.count() == 1
