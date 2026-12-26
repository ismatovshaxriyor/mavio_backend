"""Versions by hand: editing, approval, immutability, history and comparison."""

import ast
import json
from pathlib import Path

import pytest
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.notifications.models import Notification
from apps.strategy import sections
from apps.strategy.models import StrategyVersion
from tests.agent_helpers import url
from tests.helpers import add_member, assert_error, client_for
from tests.strategy_helpers import (
    approve,
    day,
    direction,
    get_version,
    pillar,
    put_section,
    ready_world,
    theme,
)

pytestmark = pytest.mark.django_db

WRITTEN = {
    "direction": direction()["direction"],
    "audience_channel": {
        "audience": "Founders",
        "pain_points": [],
        "desired_outcomes": [],
        "channel": "telegram",
        "posts_per_week": 3,
        "formats": [],
    },
    "pillars": direction()["pillars"],
    "themes": {"items": [theme()]},
    "risks": {"assumptions": [], "tracking_limits": [], "risks": []},
}


@pytest.fixture
def kit():
    return ready_world()


def create(client, product, **body):
    response = client.post(url(product, "/strategies/versions"), {"starts_on": day(0), **body})
    assert response.status_code == 201, response.content
    return response.json()


def written(client, product, version=None):
    """A complete draft, written by hand."""
    version = version or create(client, product)
    for section, content in WRITTEN.items():
        response = put_section(client, product, version, section, content)
        assert response.status_code == 200, response.content
        version = response.json()
    return version


def test_a_strategy_can_be_written_without_ai(kit):
    owner, client, product = kit
    version = create(client, product, duration_days=60)
    assert (version["number"], version["author"], version["author_name"]) == (
        "v1.0",
        "person",
        owner.full_name,
    )
    assert version["sections"]["period"] == {"starts_on": day(0), "ends_on": day(59)}
    assert version["sections"]["objectives"]["items"][0]["target"] == 1000
    assert version["missing_sections"] == [
        "direction",
        "audience_channel",
        "pillars",
        "themes",
        "risks",
    ]
    done = written(client, product, version)
    assert done["complete"] and done["revision"] == 6
    assert approve(client, product, done).json()["status"] == "active"


def test_an_edit_needs_the_revision_it_was_made_on(kit):
    _, client, product = kit
    version = create(client, product)
    content = direction()["direction"]
    assert put_section(client, product, version, "direction", content).status_code == 200
    stale = put_section(client, product, version, "direction", {**content, "title": "Other"})
    error = assert_error(stale, 409, "version_conflict")
    assert error["details"] == {"revision": 2}


@pytest.mark.parametrize(
    ("section", "content"),
    [
        ("pillars", {"items": [pillar("A", 50), pillar("B", 30), pillar("C", 30)]}),
        ("pillars", {"items": [pillar("A", 100)]}),
        ("themes", {"items": [theme(start=0, end=31)]}),
        ("themes", {"items": [theme(start=3, end=1)]}),
        ("period", {"starts_on": day(5), "ends_on": day(1)}),
        ("direction", {"title": "", "summary": "s", "rationale": "r"}),
        ("direction", {"title": "t", "summary": "s", "rationale": "r", "extra": 1}),
        ("objectives", {"items": []}),
        ("risks", "text"),
    ],
)
def test_a_section_that_does_not_fit_is_refused(kit, section, content):
    _, client, product = kit
    version = create(client, product)
    response = put_section(client, product, version, section, content)
    error = assert_error(response, 400, "validation_error")
    assert error["details"]["content"]
    assert get_version(client, product, version["id"]) == version


def test_nul_characters_are_removed(kit):
    _, client, product = kit
    version = create(client, product)
    content = {"title": "A\x00B", "summary": "s", "rationale": "r"}
    response = put_section(client, product, version, "direction", content)
    assert response.json()["sections"]["direction"]["title"] == "AB"


def test_a_person_cannot_claim_where_a_target_comes_from(kit):
    _, client, product = kit
    version = create(client, product)
    goal = version["sections"]["objectives"]["items"][0]
    content = {"items": [{**goal, "target": 2000, "baseline": 120, "target_source": "goal"}]}
    saved = put_section(client, product, version, "objectives", content).json()
    item = saved["sections"]["objectives"]["items"][0]
    assert (item["target"], item["target_source"], item["baseline"]) == (2000, "person", 120)


def test_an_unknown_section_does_not_exist(kit):
    _, client, product = kit
    version = create(client, product)
    assert put_section(client, product, version, "secrets", {}).status_code == 404


def test_approval_needs_what_the_person_saw(kit):
    _, client, product = kit
    seen = written(client, product)
    mine = {**seen["sections"]["direction"], "title": "Changed meanwhile"}
    now = put_section(client, product, seen, "direction", mine).json()
    error = assert_error(approve(client, product, seen), 409, "version_conflict")
    assert error["details"] == {"revision": now["revision"]}
    wrong_number = approve(client, product, now, number="v9.9")
    assert_error(wrong_number, 409, "version_conflict")
    assert not AuditEvent.objects.filter(action="strategy.approved").exists()
    assert StrategyVersion.objects.get().status == "draft"


def test_approval_is_recorded_with_the_exact_content(kit):
    owner, client, product = kit
    first = written(client, product)
    active = approve(client, product, first).json()
    assert (active["status"], active["approved_by"]) == ("active", owner.full_name)
    assert active["approved_at"] and active["content_hash"] == first["content_hash"]
    event = AuditEvent.objects.get(action="strategy.approved")
    assert event.metadata == {
        "number": "v1.0",
        "content_hash": first["content_hash"],
        "superseded": None,
    }
    assert event.actor == owner and event.target_label == "v1.0"
    # Repeating is harmless.
    assert approve(client, product, first).json() == active
    assert AuditEvent.objects.filter(action="strategy.approved").count() == 1

    second = written(client, product)
    assert second["number"] == "v2.0"
    assert approve(client, product, second).status_code == 200
    states = dict(StrategyVersion.objects.values_list("major", "status"))
    assert states == {1: "superseded", 2: "active"}
    old = get_version(client, product, first["id"])
    assert old["sections"] == active["sections"] and old["approved_at"] == active["approved_at"]


def test_no_audit_no_approval(kit, monkeypatch):
    """The event is written in the same transaction."""
    from apps.strategy import services

    _, client, product = kit
    version = written(client, product)

    def fail(*args, **kwargs):
        raise RuntimeError

    monkeypatch.setattr(services, "record", fail)
    client.raise_request_exception = False
    assert approve(client, product, version).status_code == 500
    assert StrategyVersion.objects.get().status == "draft"


@pytest.mark.parametrize("state", ["active", "superseded", "rejected", "archived"])
def test_only_a_draft_changes(kit, state):
    _, client, product = kit
    version = written(client, product)
    if state == "rejected":
        client.post(url(product, f"/strategies/versions/{version['id']}/reject"))
    elif state == "archived":
        StrategyVersion.objects.update(status="archived")
    else:
        approve(client, product, version)
    if state == "superseded":
        approve(client, product, written(client, product))
    content = version["sections"]["direction"]
    response = put_section(client, product, version, "direction", content)
    assert_error(response, 409, "version_not_editable")
    revise = client.post(
        url(product, f"/strategies/versions/{version['id']}/revise-section"),
        {"section": "direction", "instructions": "x"},
    )
    assert_error(revise, 409, "version_not_editable")
    if state in ("rejected", "archived"):
        assert_error(approve(client, product, version), 409, "version_not_editable")


def forced(sql, *params):
    """Run `sql` past every check of the application."""
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(sql, params)


def test_the_database_keeps_an_approved_version(kit):
    _, client, product = kit
    version = written(client, product)
    approve(client, product, version)
    row = StrategyVersion.objects.get()
    for changes in (
        {"content": {}},
        {"approved_hash": "0" * 64},
        {"approved_at": timezone.now()},
        {"approved_by_name": "Someone"},
        {"revision": 99},
        {"minor": 9},
        {"status": "draft"},
        {"status": "rejected"},
        {"status": "archived"},
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            StrategyVersion.objects.filter(pk=row.pk).update(**changes)
    with pytest.raises(DatabaseError), transaction.atomic():
        row.delete()
        connection.check_constraints()
    assert StrategyVersion.objects.get().content == row.content
    # Deleting the person's account would only drop the link to them.
    StrategyVersion.objects.update(approved_by=None)
    # The status still moves on.
    StrategyVersion.objects.update(status="superseded")
    with pytest.raises(DatabaseError), transaction.atomic():
        StrategyVersion.objects.update(status="active")


def test_the_database_refuses_an_approval_without_its_record(kit):
    _, client, product = kit
    written(client, product)
    for status in ("active", "superseded"):
        with pytest.raises(DatabaseError), transaction.atomic():
            forced("UPDATE strategy_strategyversion SET status = %s", status)


@pytest.mark.django_db(transaction=True)
def test_a_product_with_an_approved_strategy_can_be_deleted(kit):
    _, client, product = kit
    version = written(client, product)
    approve(client, product, version)
    client.post(url(product, f"/strategies/versions/{version['id']}/draft"))
    response = client.delete(url(product), {"confirm_name": product.name})
    assert response.status_code == 204, response.content
    assert not StrategyVersion.objects.exists()


def test_a_draft_from_an_older_version(kit):
    _, client, product = kit
    first = written(client, product)
    approve(client, product, first)
    path = url(product, f"/strategies/versions/{first['id']}/draft")
    copy = client.post(path).json()
    assert (copy["number"], copy["status"], copy["approved_at"]) == ("v1.1", "draft", None)
    assert copy["based_on"] == {"id": first["id"], "number": "v1.0"}
    assert copy["change_summary"] == "Copy of v1.0" and copy["sections"] == first["sections"]
    mine = {**copy["sections"]["direction"], "title": "Sharper"}
    changed = put_section(client, product, copy, "direction", mine).json()
    assert changed["change_summary"] == "Changed from v1.0: Executive direction and rationale."
    assert get_version(client, product, first["id"])["status"] == "active"


def test_reject_with_a_reason(kit):
    _, client, product = kit
    version = written(client, product)
    path = url(product, f"/strategies/versions/{version['id']}/reject")
    for _ in range(2):
        rejected = client.post(path, {"reason": "REASON-MARKER"}).json()
    assert rejected["status"] == "rejected" and rejected["rejection_reason"] == "REASON-MARKER"
    event = AuditEvent.objects.get(action="strategy.rejected")
    assert "REASON-MARKER" not in json.dumps([event.summary, event.metadata])


def test_comparison_shows_only_what_changed(kit):
    _, client, product = kit
    first = written(client, product)
    approve(client, product, first)
    copy = client.post(url(product, f"/strategies/versions/{first['id']}/draft")).json()
    pillars = {"items": [pillar("A", 40), pillar("B", 40), pillar("C", 20)]}
    put_section(client, product, copy, "pillars", pillars)
    data = client.get(url(product, f"/strategies/versions/{first['id']}/compare/{copy['id']}"))
    data = data.json()
    assert (data["from"]["number"], data["to"]["number"]) == ("v1.0", "v1.1")
    [change] = data["changes"]
    assert change["section"] == "pillars" and change["label"] == "Content pillars"
    assert change["before"] == first["sections"]["pillars"]
    assert change["after"]["items"][0]["weight"] == 40
    assert "only applies to weekly plans made after it" in data["impact"]


def test_history_and_current(kit):
    _, client, product = kit
    first = written(client, product)
    approve(client, product, first)
    second = create(client, product)
    page = client.get(url(product, "/strategies/versions")).json()
    assert [v["number"] for v in page["results"]] == ["v2.0", "v1.0"]
    assert "sections" not in page["results"][0]
    only = client.get(url(product, "/strategies/versions?status=active")).json()
    assert [v["number"] for v in only["results"]] == ["v1.0"]
    current = client.get(url(product, "/strategies/current")).json()
    assert current["active"]["id"] == first["id"] and current["draft"]["id"] == second["id"]
    assert current["generation"] is None


def test_roles(kit):
    _, client, product = kit
    editor = client_for(add_member(product.workspace, "e@example.com", "editor").user)
    admin = client_for(add_member(product.workspace, "a@example.com", "admin").user)
    viewer = client_for(add_member(product.workspace, "v@example.com", "viewer").user)
    version = written(editor, product)
    assert_error(approve(editor, product, version), 403, "permission_denied")
    path = url(product, f"/strategies/versions/{version['id']}/reject")
    assert_error(editor.post(path), 403, "permission_denied")
    assert_error(approve(viewer, product, version), 403, "permission_denied")
    assert_error(viewer.post(url(product, "/strategies/versions"), {}), 403, "permission_denied")
    assert viewer.get(url(product, "/strategies/readiness")).status_code == 200
    assert approve(admin, product, version).status_code == 200


def test_the_approvers_hear_once_of_a_draft_written_by_hand(kit):
    owner, client, product = kit
    editor = add_member(product.workspace, "e@example.com", "editor").user
    version = written(client_for(editor), product)
    mine = {**version["sections"]["direction"], "title": "Again"}
    put_section(client_for(editor), product, version, "direction", mine)
    note = Notification.objects.get(category="approval")
    assert note.recipient == owner and str(note.target_id) == version["id"]


def test_the_approved_hash_covers_number_and_sections(kit):
    _, client, product = kit
    version = written(client, product)
    content = StrategyVersion.objects.get().content
    assert version["content_hash"] == sections.content_hash("v1.0", content)
    assert version["content_hash"] != sections.content_hash("v1.1", content)
    assert version["content_hash"] != sections.content_hash("v1.0", {**content, "risks": None})


def test_no_pipeline_can_reach_approval():
    """What generates or revises imports the draft writers only: not the module that approves,
    and no status but the ones a draft may get."""
    root = Path(__file__).resolve().parents[1] / "apps"
    files = [
        *(root / "agent/pipelines").glob("*.py"),
        root / "strategy/drafts.py",
        root / "strategy/plan_drafts.py",
    ]
    for path in files:
        tree = ast.parse(path.read_text())
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        attributes = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        strings = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)}
        assert not (names | attributes) & {"approve", "reject", "ACTIVE", "SUPERSEDED"}, path
        assert "active" not in strings, path
        assert not {a for a in attributes if a.startswith("approved_") and a != "approved_at"}
