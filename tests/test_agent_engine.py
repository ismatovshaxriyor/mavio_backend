"""Failures, budget, cancel, pause, retry and recovery of runs."""

import json
from datetime import timedelta
from decimal import Decimal

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from django.utils import timezone

from apps.agent import engine, pipelines, services
from apps.agent.models import AgentRun, AgentState, RunEvent, RunStage
from apps.agent.tasks import execute_run
from apps.ai import client as ai
from apps.ai import errors as ai_errors
from apps.audit.models import AuditEvent
from apps.intelligence.models import Audience, Fact
from apps.notifications.models import Notification
from apps.usage.models import Budget, UsageRecord
from tests.agent_helpers import (
    WIRE,
    analyze,
    answer,
    audiences,
    features,
    get_run,
    information,
    queue_answers,
    retry,
    statuses,
    url,
    world,
)
from tests.helpers import add_member, assert_error, client_for
from tests.usage_helpers import set_limit

pytestmark = pytest.mark.django_db

STAGES = ("read_pages", "extract_information", "identify_features", "identify_audience")


@pytest.fixture
def acme(website, provider):
    return world(website.url("/"))


def during(monkeypatch, schema, action):
    """Run `action` while the request for `schema` is in flight, after the provider answered."""
    real = ai.generate_structured

    def wrapper(call, asked, messages, **kwargs):
        result = real(call, asked, messages, **kwargs)
        if asked.__name__ == schema:
            action()
        return result

    monkeypatch.setattr(ai, "generate_structured", wrapper)


def raising(monkeypatch, error):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(ai, "generate_structured", fail)


def start_without_worker(client, product):
    response = client.post(url(product, "/analysis"), {})
    assert response.status_code == 202, response.content
    return response.json()["id"]


def test_retry_continues_at_the_failed_stage(acme, website, provider, deliver):
    _, client, product = acme
    provider.queue(answer(information()), answer(features()), WIRE.error(500))
    run = analyze(client, product, deliver)

    assert run["status"] == "failed" and run["retryable"] is True
    assert run["error"]["code"] == "ai_unavailable"
    assert run["error"]["stage"] == "identify_audience"
    assert statuses(run) == ["completed"] * 3 + ["failed", "skipped"]
    assert not Fact.objects.exists()
    requests, fetches = len(provider.requests), len(website.requests)

    provider.queue(answer(audiences()))
    again = retry(client, run["id"], deliver)
    assert again["status"] == "completed" and again["number"] == run["number"]
    # One request more: the completed stages were not paid for or read again.
    assert len(provider.requests) == requests + 1 == 4
    assert len(website.requests) == fetches
    assert [stage["attempts"] for stage in again["stages"]] == [1, 1, 1, 2, 1]
    assert Fact.objects.count() == 3 and Audience.objects.count() == 1
    # The failed attempt stays in the run's usage.
    assert again["usage"]["calls"] == 4
    total = sum(Decimal(stage["usage"]["cost"]) for stage in again["stages"])
    assert total == Decimal(again["usage"]["cost"])


@pytest.mark.parametrize(
    "error,code,retryable",
    [
        (ai_errors.ProviderUnavailable("timeout"), "ai_unavailable", True),
        (ai_errors.RateLimited("http_429"), "ai_rate_limited", True),
        (ai_errors.InvalidCredential("http_401"), "ai_not_configured", True),
        (ai_errors.ModelNotFound("http_404"), "ai_not_configured", True),
        (ai_errors.AINotConfigured(), "ai_not_configured", True),
        (ai_errors.BadRequest("http_400"), "ai_request_rejected", False),
        (ai_errors.Refused("safety"), "ai_refused", False),
        (ai_errors.OutputTruncated("max_tokens"), "ai_output_truncated", True),
        (ai_errors.InvalidOutput("schema_mismatch", text="MARKER"), "ai_invalid_output", True),
        (SoftTimeLimitExceeded(), "timeout", True),
        (RuntimeError("MARKER in a message"), "internal_error", True),
    ],
    ids=lambda value: type(value).__name__ if isinstance(value, BaseException) else "",
)
def test_every_failure_has_a_safe_code(
    acme, deliver, monkeypatch, log_output, error, code, retryable
):
    _, client, product = acme
    raising(monkeypatch, error)
    run = analyze(client, product, deliver)
    assert run["status"] == "failed"
    assert (run["error"]["code"], run["error"]["retryable"]) == (code, retryable)
    assert run["retryable"] is retryable
    assert "MARKER" not in json.dumps(run) and "MARKER" not in log_output.raw()
    if not retryable:
        response = client.post(f"/api/v1/runs/{run['id']}/retry")
        assert_error(response, 409, "run_not_retryable")


def test_the_budget_can_run_out_in_the_middle(acme, provider, deliver, monkeypatch):
    owner, client, product = acme
    queue_answers(provider)
    with monkeypatch.context() as patch:
        during(patch, "Information", lambda: set_limit(product.workspace, "0.001"))
        run = analyze(client, product, deliver)

    assert run["status"] == "failed" and len(provider.requests) == 1
    error = run["error"]
    assert error["code"] == "ai_budget_exceeded" and error["retryable"] is True
    assert error["stage"] == "identify_features" and error["scope"] == "workspace"
    assert error["resets_at"] == Budget.objects.get().period_end.isoformat().replace("+00:00", "Z")
    assert "limit" not in error and "spent" not in error

    def refused():
        return Notification.objects.filter(title="AI work stopped by the budget")

    assert refused().count() == 1 and refused().get().recipient == owner
    again = retry(client, run["id"], deliver)
    assert again["error"]["code"] == "ai_budget_exceeded"
    assert refused().count() == 1  # once per month and scope

    set_limit(product.workspace, "50")
    provider.replies.clear()
    provider.queue(answer(features()), answer(audiences()))
    again = retry(client, run["id"], deliver)
    assert again["status"] == "completed", again["error"]


@pytest.mark.parametrize("schema,done", [("Information", 1), ("Features", 2), ("Audiences", 3)])
def test_cancel_during_a_stage(acme, provider, deliver, monkeypatch, schema, done):
    _, client, product = acme

    def cancel():
        response = client.post(f"/api/v1/runs/{AgentRun.objects.get().pk}/cancel")
        assert response.json()["status"] == "cancelled"

    during(monkeypatch, schema, cancel)
    queue_answers(provider)
    run = analyze(client, product, deliver)

    assert run["status"] == "cancelled" and run["retryable"] is False and run["error"] is None
    assert statuses(run) == ["completed"] * done + ["skipped"] * (5 - done)
    assert len(provider.requests) == done  # the one in flight finished, nothing after it
    assert UsageRecord.objects.count() == done
    assert not Fact.objects.exists()
    assert not RunStage.objects.filter(result__isnull=False).exists()
    assert_error(client.post(f"/api/v1/runs/{run['id']}/retry"), 409, "run_not_retryable")


def test_cancel_while_pages_are_read(acme, deliver, monkeypatch, provider):
    _, client, product = acme
    from apps.intelligence import sync

    real = sync.read_safely

    def read_and_cancel(*args):
        result = real(*args)
        client.post(f"/api/v1/runs/{AgentRun.objects.get().pk}/cancel")
        return result

    monkeypatch.setattr(sync, "read_safely", read_and_cancel)
    run = analyze(client, product, deliver)
    assert run["status"] == "cancelled" and provider.requests == []
    assert statuses(run) == ["skipped"] * 5


def test_cancel_before_the_worker_starts(acme, website, provider):
    _, client, product = acme
    run_id = start_without_worker(client, product)
    assert client.post(f"/api/v1/runs/{run_id}/cancel").status_code == 200
    assert client.post(f"/api/v1/runs/{run_id}/cancel").status_code == 200  # harmless
    execute_run(run_id)
    assert website.requests == [] and provider.requests == []
    assert get_run(client, run_id)["status"] == "cancelled"


def test_a_finished_run_cannot_be_cancelled_and_is_not_run_again(acme, provider, deliver):
    _, client, product = acme
    queue_answers(provider)
    run = analyze(client, product, deliver)
    assert_error(client.post(f"/api/v1/runs/{run['id']}/cancel"), 409, "run_finished")
    execute_run(run["id"])  # a duplicate delivery
    assert len(provider.requests) == 3
    assert get_run(client, run["id"])["last_event_id"] == run["last_event_id"]


def test_pause_stops_before_the_next_stage(acme, provider, deliver, monkeypatch):
    owner, client, product = acme

    def pause():
        response = client.post(url(product, "/agent/pause"))
        assert response.json()["state"]["status"] == "paused"

    queue_answers(provider)
    with monkeypatch.context() as patch:
        during(patch, "Features", pause)
        run = analyze(client, product, deliver)

    # The stage in progress is kept; the next one does not start.
    assert run["status"] == "cancelled" and run["retryable"] is True
    assert run["error"]["code"] == "agent_paused"
    assert statuses(run) == ["completed"] * 3 + ["skipped"] * 2
    assert len(provider.requests) == 2 and not Fact.objects.exists()
    assert_error(client.post(url(product, "/analysis"), {}), 409, "agent_paused")
    assert_error(client.post(f"/api/v1/runs/{run['id']}/retry"), 409, "agent_paused")

    with deliver():
        assert client.post(url(product, "/agent/resume")).json()["state"]["status"] == "active"
    # Nothing starts by itself.
    assert len(provider.requests) == 2
    assert get_run(client, run["id"])["status"] == "cancelled"

    provider.replies[:] = [answer(audiences())]
    again = retry(client, run["id"], deliver)
    assert again["status"] == "completed", again["error"]
    assert len(provider.requests) == 3
    assert list(
        AuditEvent.objects.filter(action__startswith="agent.").values_list("action", "actor")
    ) == [("agent.paused", owner.pk), ("agent.resumed", owner.pk)]


def test_pause_ends_queued_runs(acme, website):
    _, client, product = acme
    run_id = start_without_worker(client, product)
    client.post(url(product, "/agent/pause"))
    run = get_run(client, run_id)
    assert run["status"] == "cancelled" and run["error"]["code"] == "agent_paused"
    execute_run(run_id)
    assert website.requests == []


def test_archiving_stops_runs_and_deleting_removes_them(acme, deliver):
    _, client, product = acme
    run_id = start_without_worker(client, product)
    assert client.post(url(product, "/archive")).status_code == 200
    run = get_run(client, run_id)
    assert run["status"] == "cancelled" and run["error"]["code"] == "product_archived"
    assert run["retryable"] is False
    assert_error(client.post(url(product, "/analysis"), {}), 409, "product_archived")

    assert client.delete(url(product), {"confirm_name": "LaunchKit"}).status_code == 204
    assert not AgentRun.objects.exists() and not RunStage.objects.exists()
    assert not RunEvent.objects.exists() and not AgentState.objects.exists()
    execute_run(run_id)  # a late delivery


def test_a_dead_worker_is_noticed_and_its_late_write_ignored(acme, provider, deliver, monkeypatch):
    _, client, product = acme

    def die():
        AgentRun.objects.update(lease_expires_at=timezone.now() - timedelta(seconds=1))
        services.recover_runs()

    queue_answers(provider)
    with monkeypatch.context() as patch:
        during(patch, "Audiences", die)
        run = analyze(client, product, deliver)

    assert run["status"] == "failed" and run["retryable"] is True
    assert run["error"] == {
        "code": "worker_lost",
        "message": "The work was interrupted.",
        "retryable": True,
        "stage": "identify_audience",
    }
    assert statuses(run) == ["completed"] * 3 + ["failed", "skipped"]

    provider.replies[:] = [answer(audiences())]
    again = retry(client, run["id"], deliver)
    assert again["status"] == "completed", again["error"]
    assert len(provider.requests) == 4 and Fact.objects.count() == 3


def test_a_live_lease_is_left_alone(acme):
    _, client, product = acme
    run_id = start_without_worker(client, product)
    assert engine.claim(run_id)
    services.recover_runs()
    assert get_run(client, run_id)["status"] == "running"


def test_a_lost_message_is_sent_again_and_not_for_ever(acme, website, provider, deliver):
    _, client, product = acme
    run_id = start_without_worker(client, product)
    services.recover_runs()  # too early
    assert get_run(client, run_id)["status"] == "queued" and website.requests == []

    queue_answers(provider)
    AgentRun.objects.update(dispatched_at=timezone.now() - services.REDISPATCH_AFTER)
    with deliver():
        services.recover_runs()
    assert get_run(client, run_id)["status"] == "completed"

    second = start_without_worker(client, product)
    long_ago = timezone.now() - services.QUEUE_TIMEOUT - timedelta(seconds=1)
    AgentRun.objects.filter(pk=second).update(queued_at=long_ago, dispatched_at=long_ago)
    services.recover_runs()
    run = get_run(client, second)
    assert run["status"] == "failed" and run["error"]["code"] == "not_started"


def test_results_are_kept_for_a_while_only(acme, provider, deliver):
    _, client, product = acme
    provider.queue(answer(information()), WIRE.error(500))
    run = analyze(client, product, deliver)
    kept = RunStage.objects.filter(result__isnull=False)
    assert kept.count() == 2
    services.recover_runs()
    assert kept.count() == 2
    AgentRun.objects.update(finished_at=timezone.now() - services.RESULT_RETENTION)
    services.recover_runs()
    assert kept.count() == 0
    assert get_run(client, run["id"])["retryable"] is False


def test_starts_are_limited(acme, monkeypatch):
    _, client, product = acme
    monkeypatch.setattr(services, "PRODUCT_STARTS_PER_HOUR", 2)
    for _ in range(2):
        run_id = start_without_worker(client, product)
        client.post(f"/api/v1/runs/{run_id}/cancel")
    error = assert_error(client.post(url(product, "/analysis"), {}), 429, "throttled")
    assert error["details"]["retry_after"] > 0
    assert AgentRun.objects.count() == 2


def test_one_active_run_per_product(acme):
    _, client, product = acme
    run_id = start_without_worker(client, product)
    error = assert_error(client.post(url(product, "/analysis"), {}), 409, "run_in_progress")
    assert error["details"] == {"run_id": run_id}


def test_repeating_a_start_with_the_same_key_gives_the_same_run(acme):
    _, client, product = acme
    first, second = (
        client.post(url(product, "/analysis"), {}, HTTP_IDEMPOTENCY_KEY="one") for _ in range(2)
    )
    assert first.status_code == second.status_code == 202
    assert first.json()["id"] == second.json()["id"]


def test_a_new_pipeline_needs_only_to_be_registered(acme, deliver, monkeypatch):
    owner, client, product = acme
    seen = []
    pipeline = pipelines.Pipeline(
        name="sample",
        usage_operation="reporting",
        stages=(
            pipelines.Stage("one", "One", lambda c: pipelines.Outcome("Did one.", {"n": 1})),
            pipelines.Stage(
                "two", "Two", lambda c: seen.append(c.results) or pipelines.Outcome("Did two.")
            ),
        ),
        prompt_version=7,
        approval_note="Nothing to approve.",
        aliases=(),
        job="analysis",
        title=lambda product, input: "Sample",
        prepare=lambda product, input: None,
    )
    pipelines.find("analyze_product")  # load the real ones first
    monkeypatch.setitem(pipelines._registry, "sample", pipeline)
    with deliver():
        run = services.start(owner, product.pk, "sample", input={}, trigger="manual")
    detail = get_run(client, str(run.pk))
    assert detail["status"] == "completed" and statuses(detail) == ["completed"] * 2
    assert seen == [{"one": {"n": 1}}]
    assert AgentRun.objects.get().prompt_version == 7


def test_who_may_do_what_with_runs(acme, provider, deliver):
    owner, client, product = acme
    workspace = product.workspace
    run_id = start_without_worker(client, product)
    viewer = client_for(add_member(workspace, "v@example.com", "viewer").user)
    editor = client_for(add_member(workspace, "e@example.com", "editor").user)
    stranger = client_for(add_member(workspace, "s@example.com", "admin", products=[]).user)

    assert viewer.get(f"/api/v1/runs/{run_id}").status_code == 200
    assert viewer.get(url(product, "/runs")).status_code == 200
    for response in (
        viewer.post(f"/api/v1/runs/{run_id}/cancel"),
        viewer.post(f"/api/v1/runs/{run_id}/retry"),
        viewer.post(url(product, "/analysis"), {}),
        editor.post(url(product, "/agent/pause")),
        editor.put(url(product, "/agent/preferences"), {}),
    ):
        assert_error(response, 403, "permission_denied")
    for method, path in [
        ("get", ""),
        ("get", "/events"),
        ("post", "/cancel"),
        ("post", "/retry"),
    ]:
        assert_error(getattr(stranger, method)(f"/api/v1/runs/{run_id}{path}"), 404, "not_found")
    assert editor.post(f"/api/v1/runs/{run_id}/cancel").status_code == 200


def test_a_rejected_request_is_logged_for_the_administrator(acme, provider, deliver, log_output):
    _, client, product = acme
    provider.queue(WIRE.error(400, "PROVIDER-MESSAGE about data retention"))
    run = analyze(client, product, deliver)
    assert run["error"]["code"] == "ai_request_rejected"
    errors = [e for e in log_output() if e["level"] == "ERROR" and e["logger"] == "apps.ai.client"]
    assert len(errors) == 1 and "(http_400)" in errors[0]["message"]
    assert "PROVIDER-MESSAGE" not in log_output.raw()


def test_a_truncated_answer_can_be_retried_without_paying_again(acme, provider, deliver):
    _, client, product = acme
    provider.queue(answer(information()), answer(features()), WIRE.truncated())
    run = analyze(client, product, deliver)
    assert run["error"]["code"] == "ai_output_truncated" and run["retryable"] is True
    assert [body["max_output_tokens"] for body in provider.bodies()] == [8000, 8000, 10_000]

    provider.queue(answer(audiences()))
    assert retry(client, run["id"], deliver)["status"] == "completed"
    assert len(provider.requests) == 4
