"""Approvals racing each other on real PostgreSQL."""

from contextlib import contextmanager

import pytest
from django.db import transaction

from apps.audit.models import AuditEvent
from apps.strategy import services
from apps.strategy.models import StrategyVersion
from apps.workspaces.access import get_product_or_404
from tests.strategy_helpers import ready_world
from tests.test_agent_concurrency import hold, race
from tests.test_strategy_versions import written

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def two_drafts():
    owner, client, product = ready_world()
    return owner, product, [written(client, product), written(client, product)]


def approve(owner, product, version):
    def call():
        return services.approve(
            owner,
            product.pk,
            version["id"],
            ip=None,
            number=version["number"],
            content_hash=version["content_hash"],
        ).status

    return call


def statuses():
    return sorted(StrategyVersion.objects.values_list("status", flat=True))


def test_parallel_approvals_are_applied_one_after_the_other(two_drafts, monkeypatch):
    owner, product, versions = two_drafts
    hold(monkeypatch, services, "_check_approvable")
    results = race(*[approve(owner, product, version) for version in versions])
    assert results == ["active", "active"]
    assert statuses() == ["active", "superseded"]
    assert AuditEvent.objects.filter(action="strategy.approved").count() == 2


def test_the_same_approval_twice_at_once_is_one_event(two_drafts, monkeypatch):
    owner, product, versions = two_drafts
    hold(monkeypatch, services, "_check_approvable")
    race(*[approve(owner, product, versions[0])] * 2)
    assert statuses() == ["active", "draft"]
    assert AuditEvent.objects.filter(action="strategy.approved").count() == 1


def test_the_database_alone_allows_one_active_version(two_drafts, monkeypatch):
    """Without the product lock both pass the checks; the constraint still holds."""

    @contextmanager
    def unlocked(user, product_id, permission, **kwargs):
        with transaction.atomic():
            product = get_product_or_404(user, product_id)
            yield product

    owner, product, versions = two_drafts
    monkeypatch.setattr(services, "product_write", unlocked)
    hold(monkeypatch, services, "_check_approvable")
    results = race(*[approve(owner, product, version) for version in versions])
    assert sorted(results) == ["active", "version_conflict"]
    assert statuses() == ["active", "draft"]
    assert AuditEvent.objects.filter(action="strategy.approved").count() == 1


def test_an_edit_and_an_approval_never_both_happen(two_drafts, monkeypatch):
    owner, product, [version, _] = two_drafts
    hold(monkeypatch, services, "_check_revision")
    hold(monkeypatch, services, "_check_approvable")
    content = {**version["sections"]["direction"], "title": "Changed at the same moment"}

    def edit():
        services.edit_section(
            owner,
            product.pk,
            version["id"],
            "direction",
            revision=version["revision"],
            content=content,
        )
        return "edited"

    results = race(approve(owner, product, version), edit)
    stored = StrategyVersion.objects.get(pk=version["id"])
    if stored.status == "active":
        assert results == ["active", "version_not_editable"]
        assert stored.content["direction"]["title"] != content["title"]
    else:
        assert results == ["version_conflict", "edited"]
        assert stored.status == "draft"
