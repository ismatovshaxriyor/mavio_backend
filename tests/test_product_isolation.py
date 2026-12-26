"""Products of one workspace are isolated from each other, and an archived one is read-only."""

import pytest

from apps.audit.models import AuditEvent
from apps.products.models import Product
from tests.helpers import (
    add_member,
    assert_error,
    client_for,
    make_product,
    make_user,
    make_workspace,
)
from tests.product_helpers import BOT_TOKEN, GOAL, P, fill_product, png_upload
from tests.test_tenancy import PARAMETER, scoped_routes, url_for

pytestmark = pytest.mark.django_db

OBJECT_IDS = (
    "conversation_id",
    "entry_id",
    "report_id",
    "source_id",
    "fact_id",
    "conflict_id",
    "audience_id",
    "competitor_id",
    "goal_id",
    "version_id",
    "other_id",
    "suggestion_id",
    "plan_id",
    "task_id",
    "content_id",
    "revision_id",
    "picture_id",
    "publication_id",
    "link_id",
)

V = f"{P}/strategies/versions/<uuid:version_id>"
G = f"{V}/suggestions/<uuid:suggestion_id>"
W = f"{P}/weekly-plans/<uuid:plan_id>"
T = f"{P}/tasks/<uuid:task_id>"
PUB = f"{P}/publications/<uuid:publication_id>"
TG = f"{P}/integrations/telegram"

C = f"{P}/content/<uuid:content_id>"
CS = f"{C}/suggestions/<uuid:revision_id>"
IMG = f"{C}/image-proposals/<uuid:picture_id>"

# A valid body for every write under a product, so that validation never answers first.
ENTRIES = f"{P}/goals/<uuid:goal_id>/kpi-entries"
CHAT = f"{P}/conversations/<uuid:conversation_id>"
WRITES = {
    ("post", ENTRIES): {"value": 1, "day": "2026-01-05"},
    ("patch", f"{ENTRIES}/<uuid:entry_id>"): {"value": 2},
    ("delete", f"{ENTRIES}/<uuid:entry_id>"): None,
    ("post", f"{P}/weekly-reports"): {},
    ("post", f"{P}/weekly-reports/<uuid:report_id>/insights"): None,
    ("post", f"{C}/fact-check"): {"version": 2},
    ("patch", P): {"name": "Renamed"},
    ("delete", P): {"confirm_name": "LaunchKit"},
    ("post", f"{P}/archive"): None,
    ("post", f"{P}/restore"): None,
    ("put", f"{P}/icon"): lambda: {"file": png_upload()},
    ("delete", f"{P}/icon"): None,
    ("patch", f"{P}/onboarding"): {"current_step": 2},
    ("post", f"{P}/onboarding/finish"): None,
    ("post", f"{P}/sources"): {"type": "note", "text": "x"},
    ("patch", f"{P}/sources/<uuid:source_id>"): {"label": "y"},
    ("delete", f"{P}/sources/<uuid:source_id>"): None,
    ("post", f"{P}/sources/<uuid:source_id>/resync"): None,
    ("post", f"{P}/facts"): {"key": "pricing", "value": "Free"},
    ("patch", f"{P}/facts/<uuid:fact_id>"): {"version": 1, "label": "y"},
    ("delete", f"{P}/facts/<uuid:fact_id>"): None,
    ("post", f"{P}/facts/<uuid:fact_id>/confirm"): {"version": 1},
    ("post", f"{P}/conflicts/<uuid:conflict_id>/resolve"): {"resolution": "keep"},
    ("post", f"{P}/audiences"): {"kind": "secondary", "name": "DevRel"},
    ("patch", f"{P}/audiences/<uuid:audience_id>"): {"name": "y"},
    ("delete", f"{P}/audiences/<uuid:audience_id>"): None,
    ("post", f"{P}/competitors"): {"name": "Headway"},
    ("patch", f"{P}/competitors/<uuid:competitor_id>"): {"name": "y"},
    ("delete", f"{P}/competitors/<uuid:competitor_id>"): None,
    ("post", f"{P}/goals"): GOAL,
    ("patch", f"{P}/goals/<uuid:goal_id>"): {"target": 5},
    ("delete", f"{P}/goals/<uuid:goal_id>"): None,
    ("put", f"{P}/brand"): {"tone": "playful"},
    ("post", f"{P}/agent/pause"): None,
    ("post", f"{P}/agent/resume"): None,
    ("put", f"{P}/agent/preferences"): {
        "content_language": "ru",
        "planning_day": "monday",
        "planning_time": "08:00",
        "report_day": "friday",
        "report_time": "09:00",
        "auto_weekly_report": True,
        "auto_content_drafts": False,
        "notify_recommendations": False,
    },
    ("post", f"{P}/analysis"): {},
    ("post", f"{P}/strategies/generate"): {},
    ("post", f"{P}/strategies/versions"): {},
    ("post", f"{V}/draft"): None,
    ("put", f"{V}/sections/<slug:section>"): {"revision": 1, "content": {}},
    ("post", f"{V}/revise-section"): {"section": "direction", "instructions": "Shorter"},
    ("post", f"{G}/accept"): {"revision": 1},
    ("post", f"{G}/discard"): None,
    ("post", f"{V}/approve"): {"number": "v1.0", "content_hash": "x"},
    ("post", f"{V}/reject"): {},
    ("post", f"{P}/weekly-plans"): {},
    ("post", f"{P}/weekly-plans/generate"): {},
    ("put", W): {"revision": 1, "content": {"title": "Week 1"}},
    ("post", f"{W}/approve"): {"number": 1, "content_hash": "x"},
    ("post", f"{W}/reject"): {},
    ("post", f"{W}/pause"): None,
    ("post", f"{W}/resume"): None,
    ("post", f"{P}/tasks"): {"title": "A", "type": "research", "assignee_type": "user"},
    ("patch", T): {"version": 1, "title": "y"},
    ("post", f"{T}/schedule"): {"version": 1, "scheduled_at": None},
    ("post", f"{T}/approve"): {"version": 1},
    ("post", f"{T}/start"): {"version": 1},
    ("post", f"{T}/complete"): {"version": 1},
    ("post", f"{T}/fail"): {"version": 1},
    ("post", f"{T}/retry"): {"version": 1},
    ("post", f"{T}/cancel"): {"version": 1, "scope": "task"},
    ("post", f"{P}/content"): {"title": "A post"},
    ("post", f"{P}/content/generate"): {},
    ("post", f"{C}/versions"): {"version": 2, "title": "y"},
    ("post", f"{C}/versions/<int:number>/checks/acknowledge"): {"key": "x"},
    ("post", f"{C}/image"): lambda: {"version": 2, "file": png_upload()},
    ("post", f"{C}/restore"): {"version": 2, "from_version": 1},
    ("post", f"{C}/duplicate"): None,
    ("post", f"{C}/submit"): {"version": 2},
    ("post", f"{C}/withdraw"): {"version": 2},
    ("post", f"{C}/approve"): {"version": 2},
    ("post", f"{C}/request-changes"): {"version": 2, "comment": "x"},
    ("post", f"{C}/schedule"): {"version": 2, "scheduled_at": "2030-01-01T00:00:00Z"},
    ("post", f"{C}/unschedule"): {"version": 2},
    ("post", f"{C}/revise"): {"version": 2, "instructions": "Shorter"},
    ("post", f"{CS}/accept"): {"version": 2},
    ("post", f"{CS}/discard"): None,
    ("post", f"{C}/image-proposals"): {"version": 2},
    ("post", f"{IMG}/accept"): {"version": 2},
    ("post", f"{IMG}/dismiss"): None,
    ("post", f"{C}/track-links"): {"version": 2},
    ("put", f"{P}/tracking"): {"enabled": True, "destination_url": "https://example.com"},
    ("post", f"{P}/tracking/test"): {"url": "https://example.com/a"},
    ("post", f"{P}/links"): {"url": "https://example.com/a"},
    ("patch", f"{P}/links/<uuid:link_id>"): {"enabled": False},
    ("post", f"{C}/publish"): {"version": 2},
    ("post", f"{PUB}/retry"): None,
    ("post", f"{PUB}/mark-published"): {},
    ("post", f"{PUB}/confirm-not-sent"): None,
    ("put", f"{TG}/token"): {"token": BOT_TOKEN},
    ("put", f"{TG}/channel"): {"channel": "@some_channel"},
    ("post", f"{TG}/verify"): None,
    ("post", f"{TG}/test-post"): None,
    ("put", f"{TG}/preferences"): {"days": ["mon"], "window_from": None, "window_to": None},
    ("post", f"{TG}/disconnect"): {"confirm": "LaunchKit"},
    ("post", f"{P}/conversations"): None,
    ("patch", CHAT): {"title": "Renamed"},
    ("delete", CHAT): None,
    ("post", f"{CHAT}/messages"): {"text": "hello"},
    ("post", f"{CHAT}/stop"): None,
}
ALLOWED_WHEN_ARCHIVED = {("delete", P), ("post", f"{P}/archive"), ("post", f"{P}/restore")}


def product_routes():
    return [(route, methods) for route, methods in scoped_routes() if route.startswith(P)]


def send(client, method, route, url):
    if method == "get":
        return client.get(url)
    body = WRITES[method, route]
    if callable(body):
        return getattr(client, method)(url, body(), format="multipart")
    return getattr(client, method)(url, body)


@pytest.fixture
def world():
    owner = make_user()
    workspace = make_workspace(owner)
    kit = make_product(workspace, "LaunchKit")
    flow = make_product(workspace, "FlowDesk")
    ids = fill_product(kit)
    return owner, workspace, kit, flow, {**ids, "product_id": kit.pk}


def test_every_write_route_has_a_body():
    writes = {(m, route) for route, methods in product_routes() for m in methods if m != "get"}
    assert writes == set(WRITES)


@pytest.mark.parametrize("role", ["admin", "editor", "viewer"])
def test_a_restricted_member_cannot_reach_another_product(world, role):
    _, workspace, _, flow, ids = world
    member = add_member(workspace, f"{role}@example.com", role, products=[flow])
    client = client_for(member.user)
    for route, methods in product_routes():
        for method in methods:
            response = send(client, method, route, url_for(route, ids))
            assert response.status_code == 404, (role, method, route)


def test_an_object_of_one_product_does_not_exist_under_another(world):
    owner, _, _, flow, ids = world
    client = client_for(owner)
    tried = set()
    for route, methods in product_routes():
        if not set(PARAMETER.findall(route)) & set(OBJECT_IDS):
            continue
        url = url_for(route, {**ids, "product_id": flow.pk})
        for method in methods:
            response = send(client, method, route, url)
            assert response.status_code == 404, (method, route, response.content)
            tried |= set(PARAMETER.findall(route)) & set(OBJECT_IDS)
    assert tried == set(OBJECT_IDS)


def test_an_archived_product_is_read_only(world):
    owner, _, kit, _, ids = world
    client = client_for(owner)
    assert client.post(f"/api/v1/products/{kit.pk}/archive").status_code == 200
    events = AuditEvent.objects.count()
    for route, methods in product_routes():
        url = url_for(route, ids)
        for method in methods:
            if method == "get":
                status = 404 if route.endswith("/icon") else 200
                assert client.get(url).status_code == status, route
            elif (method, route) not in ALLOWED_WHEN_ARCHIVED:
                response = send(client, method, route, url)
                assert_error(response, 409, "product_archived")
    assert AuditEvent.objects.count() == events
    assert client.post(f"/api/v1/products/{kit.pk}/restore").status_code == 200
    assert client.patch(f"/api/v1/products/{kit.pk}", {"name": "Again"}).status_code == 200


def test_a_viewer_reads_and_writes_nothing(world):
    _, workspace, _, _, ids = world
    client = client_for(add_member(workspace, "v@example.com", "viewer").user)
    for route, methods in product_routes():
        url = url_for(route, ids)
        for method in methods:
            response = send(client, method, route, url)
            if method == "get":
                assert response.status_code in (200, 404), route
            else:
                assert_error(response, 403, "permission_denied")


def test_an_editor_edits_knowledge_but_not_the_product(world):
    _, workspace, _, _, ids = world
    client = client_for(add_member(workspace, "e@example.com", "editor").user)
    base = f"/api/v1/products/{ids['product_id']}"
    assert client.put(f"{base}/brand", {"tone": "playful"}).status_code == 200
    assert client.post(f"{base}/competitors", {"name": "Headway"}).status_code == 201
    assert_error(client.patch(base, {"name": "x"}), 403, "permission_denied")
    assert_error(client.post(f"{base}/archive"), 403, "permission_denied")
    assert_error(client.patch(f"{base}/onboarding", {"current_step": 2}), 403, "permission_denied")
    assert Product.objects.get(pk=ids["product_id"]).status == "active"
