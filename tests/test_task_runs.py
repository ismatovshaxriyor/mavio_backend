"""A writing task of Mavio with its run: stages, draft, failure and another try."""

import pytest

from apps.agent.models import AgentRun
from apps.content.models import Content
from apps.tasks.models import Task
from tests.agent_helpers import WIRE, answer, url, world

pytestmark = pytest.mark.django_db

POST = {
    "title": "A tip",
    "headline": "Release notes without the writing",
    "paragraphs": ["Acme writes them from merged pull requests."],
    "call_to_action": "",
    "not_done": [],
}


@pytest.fixture
def writing(provider):
    _, client, product = world()
    made = client.post(
        url(product, "/tasks"),
        {"title": "Write a tip", "type": "content_creation", "assignee_type": "mavio"},
    ).json()
    return client, product, made


def read(client, product, made):
    return client.get(url(product, f"/tasks/{made['id']}")).json()


def start(client, product, made, commits):
    version = read(client, product, made)["version"]
    with commits(execute=True):
        response = client.post(url(product, f"/tasks/{made['id']}/start"), {"version": version})
    assert response.status_code == 200, response.content
    return read(client, product, made)


def test_the_task_shows_its_run_and_draft(writing, provider, django_capture_on_commit_callbacks):
    client, product, made = writing
    assert (made["run"], made["posts"]) == (None, [])
    provider.queue(answer(POST))

    body = start(client, product, made, django_capture_on_commit_callbacks)

    assert body["run"]["status"] == "completed", body["run"]
    assert [stage["name"] for stage in body["run"]["stages"]] == ["prepare_draft", "write_draft"]
    [post] = body["posts"]
    assert (post["status"], body["status"]) == ("draft", "in_progress")

    with django_capture_on_commit_callbacks(execute=True):
        sent = client.post(
            url(product, f"/content/{post['id']}/submit"), {"version": post["current_version"]}
        )
    assert sent.status_code == 200, sent.content
    assert read(client, product, made)["status"] == "waiting_for_approval"


def test_a_failed_run_is_taken_up_again_in_the_same_draft(
    writing, provider, django_capture_on_commit_callbacks
):
    client, product, made = writing
    provider.queue(WIRE.error(503))
    body = start(client, product, made, django_capture_on_commit_callbacks)
    assert (body["status"], body["run"]["error_code"]) == ("failed", "ai_unavailable")
    assert body["run"]["retryable"] is True

    provider.queue(answer(POST))
    with django_capture_on_commit_callbacks() as callbacks:
        retried = client.post(f"/api/v1/runs/{body['run']['id']}/retry")
    assert retried.status_code == 202, retried.content
    assert read(client, product, made)["status"] == "in_progress"
    for callback in callbacks:
        callback()

    assert read(client, product, made)["run"]["status"] == "completed"
    assert Content.objects.filter(task_id=made["id"]).count() == 1


def test_an_old_run_of_a_task_started_again_is_left_alone(
    writing, provider, django_capture_on_commit_callbacks
):
    client, product, made = writing
    provider.queue(WIRE.error(503))
    first = start(client, product, made, django_capture_on_commit_callbacks)["run"]
    version = read(client, product, made)["version"]
    client.post(url(product, f"/tasks/{made['id']}/retry"), {"version": version})
    provider.queue(answer(POST))
    start(client, product, made, django_capture_on_commit_callbacks)

    response = client.post(f"/api/v1/runs/{first['id']}/retry")

    assert response.json()["error"]["code"] == "run_not_retryable"


@pytest.mark.parametrize("scope", ["attempt", "task"])
def test_stopping_the_task_stops_its_run(writing, django_capture_on_commit_callbacks, scope):
    client, product, made = writing
    with django_capture_on_commit_callbacks():  # the worker has not taken it
        client.post(url(product, f"/tasks/{made['id']}/start"), {"version": made["version"]})
    version = read(client, product, made)["version"]

    response = client.post(
        url(product, f"/tasks/{made['id']}/cancel"), {"version": version, "scope": scope}
    )

    assert response.status_code == 200, response.content
    assert AgentRun.objects.get().status == "cancelled"
    expected = "planned" if scope == "attempt" else "cancelled"
    assert Task.objects.get(pk=made["id"]).status == expected


@pytest.mark.parametrize(
    "type", ["research", "content_review", "performance_analysis", "strategy_review"]
)
def test_what_mavio_cannot_do_says_so(provider, type):
    _, client, product = world()
    made = client.post(
        url(product, "/tasks"), {"title": "x", "type": type, "assignee_type": "mavio"}
    ).json()

    response = client.post(url(product, f"/tasks/{made['id']}/start"), {"version": 1})

    assert made["cannot_run_reason"] == "mavio_cannot_run"
    assert response.json()["error"]["code"] == "task_cannot_run_yet"
