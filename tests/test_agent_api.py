"""The agent pages: overview, controls, preferences, run list and workspace activity."""

import json
from datetime import timedelta
from importlib import import_module

import pytest
from asgiref.sync import async_to_sync
from django.apps import apps
from django.utils import timezone

from apps.agent.models import AgentRun, AgentState, RunEvent, RunStage
from apps.agent.tasks import execute_run
from apps.audit.models import AuditEvent
from apps.notifications.models import Notification
from tests.agent_helpers import WIRE, analyze, answer, information, queue_answers, url, world
from tests.helpers import add_member, assert_error, client_for, make_product
from tests.product_helpers import make_run

pytestmark = pytest.mark.django_db


def test_a_new_product_has_an_agent():
    _, client, product = world()
    response = client.post(f"/api/v1/workspaces/{product.workspace_id}/products", {"name": "New"})
    assert response.status_code == 201
    state = AgentState.objects.get(product=response.json()["id"])
    assert state.status == "active"


def test_existing_products_get_an_agent_by_migration():
    _, _, product = world()
    paused = make_product(product.workspace, "Paused")
    AgentState.objects.create(product=paused, status="paused")
    migration = import_module("apps.agent.migrations.0002_backfill_state")
    migration.create_states(apps, None)
    states = dict(AgentState.objects.values_list("product__name", "status"))
    assert states == {"LaunchKit": "active", "Paused": "paused"}


def test_the_overview_shows_only_what_is_measured():
    _, client, product = world()
    data = client.get(url(product, "/agent")).json()
    assert data["state"] == {"status": "active", "paused_at": None, "paused_by": None}
    assert data["autonomy"] == "assisted" and data["current_run"] is None
    assert data["last_activity_at"] is None
    metrics = data["metrics"]
    assert metrics["waiting_for_approval"] == {
        "value": 0,
        "status": "measured",
        "source": "approvals",
        "reason": None,
    }
    assert metrics["active_runs"]["value"] == 0
    assert metrics["ai_cost_month"]["value"] == "0.000000"

    make_run(product, status="completed", finished_at=timezone.now())
    make_run(product, status="failed", finished_at=timezone.now())
    make_run(product, status="partial", finished_at=timezone.now() - timedelta(days=8))
    queued = make_run(product, operation="other")
    running = make_run(product, status="running")
    data = client.get(url(product, "/agent")).json()
    assert data["current_run"]["id"] == str(running.pk) != str(queued.pk)
    values = {name: metric["value"] for name, metric in data["metrics"].items()}
    assert values["active_runs"] == 2 and values["completed_7d"] == 1
    assert values["failed_or_partial_7d"] == 1


def test_the_controls_cannot_be_changed():
    _, client, product = world()
    data = client.get(url(product, "/agent/controls")).json()
    assert [c["key"] for c in data["allowed"] if c["available"]] == ["product_knowledge_analysis"]
    assert "telegram_publishing" in [c["key"] for c in data["approval_required"]]
    assert [c["key"] for c in data["restricted"]] == [
        "spending_money",
        "changing_integration_credentials",
        "changing_team_permissions",
        "deleting_products",
        "increasing_ai_budget",
    ]
    for method in ("put", "patch", "post", "delete"):
        response = getattr(client, method)(url(product, "/agent/controls"), {"restricted": []})
        assert_error(response, 405, "method_not_allowed")


PREFERENCES = {
    "content_language": "ru",
    "planning_day": "sunday",
    "planning_time": "18:00",
    "report_day": "friday",
    "report_time": "09:00",
    "auto_weekly_report": True,
    "auto_content_drafts": True,
    "notify_recommendations": False,
}


def test_preferences():
    _, client, product = world()
    default = client.get(url(product, "/agent/preferences")).json()
    assert default == {
        "content_language": "",
        "effective_content_language": "en-US",
        "planning_day": "monday",
        "planning_time": "08:00",
        "report_day": "monday",
        "report_time": "09:00",
        "auto_weekly_report": False,
        "auto_content_drafts": False,
        "auto_weekly_plan": False,
        "notify_recommendations": False,
        "automation": [],
    }
    saved = client.put(url(product, "/agent/preferences"), PREFERENCES).json()
    # Left out of the body, the newest switch stays as it was.
    kept = {"auto_weekly_plan": False, "automation": []}
    assert saved == {**PREFERENCES, **kept, "effective_content_language": "ru"}
    assert client.get(url(product, "/agent/preferences")).json() == saved
    bad = {**PREFERENCES, "planning_time": "8 pm", "content_language": "de"}
    error = assert_error(
        client.put(url(product, "/agent/preferences"), bad), 400, "validation_error"
    )
    assert set(error["details"]) == {"planning_time", "content_language"}
    missing = client.put(url(product, "/agent/preferences"), {})
    assert_error(missing, 400, "validation_error")


def test_pausing_twice_is_one_event():
    owner, client, product = world()
    for _ in range(2):
        data = client.post(url(product, "/agent/pause")).json()
    assert data["state"]["paused_by"] == owner.full_name and data["state"]["paused_at"]
    for _ in range(2):
        client.post(url(product, "/agent/resume"))
    assert AuditEvent.objects.filter(action__startswith="agent.").count() == 2


def test_the_run_list_filters_and_pages():
    _, client, product = world()
    old = make_run(product, status="failed")
    AgentRun.objects.filter(pk=old.pk).update(created_at="2026-01-01T00:00:00Z")
    make_run(product, status="completed")
    make_run(product, status="completed", operation="other")

    def numbers(query=""):
        response = client.get(url(product, f"/runs{query}"))
        assert response.status_code == 200, response.content
        return [run["number"] for run in response.json()["results"]]

    assert numbers() == ["run_lk_0003", "run_lk_0002", "run_lk_0001"]
    assert numbers("?status=failed") == ["run_lk_0001"]
    assert numbers("?operation=other") == ["run_lk_0003"]
    assert numbers("?to=2026-02-01T00:00:00Z") == ["run_lk_0001"]
    assert numbers("?from=2026-02-01T00:00:00Z") == ["run_lk_0003", "run_lk_0002"]
    page = client.get(url(product, "/runs?page_size=2")).json()
    assert len(page["results"]) == 2 and page["next"]
    assert_error(client.get(url(product, "/runs?status=nope")), 400, "validation_error")


def test_workspace_activity_shows_the_members_products_only():
    owner, client, product = world()
    workspace = product.workspace
    other = make_product(workspace, "FlowDesk")
    make_run(other, status="failed", finished_at=timezone.now())
    running = make_run(product, status="running")
    client.post(url(other, "/agent/pause"))
    path = f"/api/v1/workspaces/{workspace.pk}/agent-activity"

    rows = {row["name"]: row for row in client.get(path).json()["results"]}
    assert rows["LaunchKit"]["current_run"]["id"] == str(running.pk)
    assert rows["FlowDesk"]["state"]["status"] == "paused"
    assert rows["FlowDesk"]["failed_or_partial_7d"]["value"] == 1
    approvals = rows["FlowDesk"]["pending_approvals"]
    assert (approvals["status"], approvals["value"]) == ("measured", 0)

    member = add_member(workspace, "r@example.com", "viewer", products=[other])
    results = client_for(member.user).get(path).json()["results"]
    assert [row["name"] for row in results] == ["FlowDesk"]


SITE_MARKER, MODEL_MARKER = "SITE-MARKER-7c1", "MODEL-MARKER-9d4"


def test_no_site_text_or_model_output_leaves_through_a_run(
    website, provider, deliver, log_output, monkeypatch
):
    website.page("/features", f"<p>GitHub integration for every repository. {SITE_MARKER}</p>")
    owner, client, product = world(website.url("/"))
    sent = []
    real = execute_run.delay
    monkeypatch.setattr(execute_run, "delay", lambda *args: sent.append(args) or real(*args))
    queue_answers(
        provider,
        info=information(
            summary={"value": MODEL_MARKER, "source": 1, "quote": SITE_MARKER + " nowhere"},
        ),
    )
    provider.replies.insert(1, answer({"features": MODEL_MARKER}))
    run = analyze(client, product, deliver)
    assert run["status"] == "completed", run["error"]
    assert any(SITE_MARKER in json.dumps(body) for body in provider.bodies())

    # A failing run too.
    provider.replies[:] = [answer(information()), WIRE.error(500, MODEL_MARKER)]
    failed = analyze(client, product, deliver)
    events = client.get(f"/api/v1/runs/{run['id']}/events")
    assert events.status_code == 200

    async def collect():
        return [chunk.decode() async for chunk in events.streaming_content]

    visible = "".join(
        [
            json.dumps([run, failed]),
            "".join(async_to_sync(collect)()),
            json.dumps(list(RunEvent.objects.values_list("data", flat=True))),
            client.get(url(product, "/runs")).content.decode(),
            client.get(url(product, "/agent")).content.decode(),
            json.dumps(list(AuditEvent.objects.values()), default=str),
            json.dumps(list(Notification.objects.values()), default=str),
            json.dumps(list(AgentRun.objects.values()), default=str),
            json.dumps(list(RunStage.objects.values()), default=str),
            log_output.raw(),
            str(sent),
        ]
    )
    for marker in (SITE_MARKER, MODEL_MARKER, "test-key-"):
        assert marker not in visible, marker
    assert len(sent) == 2 and all(len(args) == 1 for args in sent)
