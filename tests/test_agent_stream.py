"""The live events of a run over server-sent events."""

import json

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.contrib.sessions.models import Session

from apps.agent import lifecycle
from apps.agent.models import AgentRun, RunEvent
from apps.workspaces.models import Membership
from tests.helpers import (
    add_member,
    assert_error,
    client_for,
    make_product,
    make_user,
    make_workspace,
)
from tests.product_helpers import make_run

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def quick(settings):
    settings.AGENT_STREAM_POLL_SECONDS = 0.01
    settings.AGENT_STREAM_HEARTBEAT_SECONDS = 0.03
    settings.AGENT_STREAM_SECONDS = 5


@pytest.fixture
def world():
    owner = make_user()
    workspace = make_workspace(owner)
    product = make_product(workspace)
    run = make_run(product, status="running")
    add_events(run, 3)
    return owner, workspace, product, run


def add_events(run, count, status=None):
    with lifecycle.locked_run(run.pk) as locked:
        for _ in range(count):
            lifecycle.emit(locked, "stage", {"n": locked.last_sequence + 1})
        if status:
            locked.status = status
        locked.save()


def open_stream(client, run, last=None, **headers):
    if last is not None:
        headers["HTTP_LAST_EVENT_ID"] = str(last)
    return client.get(f"/api/v1/runs/{run.pk}/events", HTTP_ACCEPT="text/event-stream", **headers)


def ids(chunks):
    return [int(c.split("\n")[0][4:]) for c in chunks if c.startswith("id: ")]


def read_all(response):
    async def collect():
        return [chunk.decode() async for chunk in response.streaming_content]

    return async_to_sync(collect)()


def read_while(response, change, after=3):
    """Read `after` events, apply `change`, then read to the end."""

    async def collect():
        chunks, changed = [], False
        async for chunk in response.streaming_content:
            chunks.append(chunk.decode())
            if not changed and len(ids(chunks)) >= after:
                changed = True
                await sync_to_async(change)()
        return chunks

    return async_to_sync(collect)()


def test_a_finished_run_is_sent_and_the_stream_ends(world):
    owner, _, _, run = world
    add_events(run, 1, status="completed")
    response = open_stream(client_for(owner), run)
    assert response.status_code == 200 and response.is_async
    assert response["Content-Type"] == "text/event-stream"
    assert response["Cache-Control"] == "no-cache, no-transform"
    assert response["X-Accel-Buffering"] == "no"
    chunks = read_all(response)
    assert chunks[0] == "retry: 3000\n\n" and chunks[-1] == "event: end\ndata: {}\n\n"
    assert ids(chunks) == [1, 2, 3, 4]
    assert chunks[1] == f"id: 1\nevent: stage\ndata: {json.dumps({'n': 1})}\n\n"


def test_reconnecting_resumes_without_loss_or_repeats(world):
    owner, _, _, run = world
    client = client_for(owner)
    first = read_while(open_stream(client, run), lambda: add_events(run, 2, "completed"))
    assert ids(first) == [1, 2, 3, 4, 5]
    assert ids(read_all(open_stream(client, run, last=2))) == [3, 4, 5]
    by_query = client.get(f"/api/v1/runs/{run.pk}/events?last_event_id=4")
    assert ids(read_all(by_query)) == [5]
    # Nothing more will come: EventSource stops reconnecting on 204.
    assert open_stream(client, run, last=5).status_code == 204
    assert_error(open_stream(client, run, last="x"), 400, "validation_error")


def test_long_histories_come_in_batches(world):
    owner, _, _, run = world
    add_events(run, 250, status="completed")
    assert ids(read_all(open_stream(client_for(owner), run))) == list(range(1, 254))


def test_heartbeats_and_the_longest_connection(world, settings):
    owner, _, _, run = world
    settings.AGENT_STREAM_SECONDS = 0.2
    chunks = read_all(open_stream(client_for(owner), run))
    assert ": ping\n\n" in chunks
    assert not any(c.startswith("event: end") for c in chunks)  # the browser reconnects


@pytest.mark.parametrize("loss", ["membership", "access", "session", "account"])
def test_a_viewer_who_lost_access_stops_receiving(world, loss):
    _, workspace, product, run = world
    member = add_member(workspace, "m@example.com", "viewer", products=[product])
    client = client_for(member.user)

    def lose():
        if loss == "membership":
            Membership.objects.filter(pk=member.pk).delete()
        elif loss == "access":
            member.accesses.all().delete()
        elif loss == "session":
            Session.objects.all().delete()
        else:
            type(member.user).objects.filter(pk=member.user_id).update(is_active=False)
        add_events(run, 2)

    chunks = read_while(open_stream(client, run), lose)
    assert ids(chunks) == [1, 2, 3]


def test_streams_per_user_are_limited_and_freed(world, settings):
    owner, _, _, run = world
    settings.AGENT_STREAMS_PER_USER = 2
    client = client_for(owner)
    open_one, _open_two = open_stream(client, run), open_stream(client, run)
    refused = open_stream(client, run)
    assert assert_error(refused, 429, "throttled")["details"] == {"retry_after": 30}
    AgentRun.objects.update(status="completed")
    read_all(open_one)
    assert open_stream(client, run).status_code == 200


def test_who_may_listen(world):
    _, _, _, run = world
    outsider = make_user("o@example.com")
    make_workspace(outsider, "Other")
    assert_error(open_stream(client_for(outsider), run), 404, "not_found")
    assert_error(open_stream(client_for(), run), 401, "not_authenticated")
    assert RunEvent.objects.count() == 3
