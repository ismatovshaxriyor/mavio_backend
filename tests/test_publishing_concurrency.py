"""Real transactions against each other: a post goes out at most once, and what stops it in time
stops it."""

from threading import Event, Thread

import pytest
from django.db import connection, transaction
from django.utils import timezone

from apps.agent import services as agent
from apps.agent.models import AgentState
from apps.content import approval, services
from apps.content.models import Content
from apps.core.errors import APIError
from apps.integrations import telegram
from apps.publishing import dispatch
from apps.publishing import services as publications
from apps.publishing.models import Publication, PublicationAttempt
from apps.tasks import services as tasks
from apps.tasks.models import Task
from tests.agent_helpers import world
from tests.publishing_helpers import age_attempt, due, make_post, schedule
from tests.test_agent_concurrency import hold, race

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def setup(bot_api):
    owner, _, product = world()
    return owner, product, make_post(owner, product)


def taken(setup) -> str:
    """A due post a worker has taken but not yet looked at."""
    owner, product, content = setup
    publication = due(schedule(owner, product, content))
    Publication.objects.update(status="validating", claimed_at=timezone.now())
    return str(publication.pk)


def sending(publication_id):
    def run():
        dispatch.send(publication_id)
        return "ran"

    return run


def doing(call):
    def run():
        call()
        return "done"

    return run


def test_two_workers_on_one_post(setup, bot_api, monkeypatch):
    publication_id = taken(setup)
    hold(monkeypatch, approval, "publishable")
    race(sending(publication_id), sending(publication_id))
    assert len(bot_api.sent()) == 1
    assert PublicationAttempt.objects.count() == 1


def test_two_ticks_on_one_post(setup, bot_api, monkeypatch):
    owner, product, content = setup
    due(schedule(owner, product, content))
    hold(monkeypatch, dispatch, "claim")
    race(doing(dispatch.tick), doing(dispatch.tick))
    assert len(bot_api.sent()) == 1


def test_a_tick_passes_over_what_another_holds(setup, bot_api):
    owner, product, content = setup
    due(schedule(owner, product, content))
    locked, release = Event(), Event()

    def hold_the_row():
        with transaction.atomic():
            Publication.objects.select_for_update().get()
            locked.set()
            release.wait(timeout=10)
        connection.close()

    other = Thread(target=hold_the_row)
    other.start()
    assert locked.wait(timeout=10)
    finished = Event()

    def tick():
        dispatch.tick()
        finished.set()
        connection.close()

    ticking = Thread(target=tick)
    ticking.start()
    try:
        assert finished.wait(timeout=5), "the tick waited for a locked row"
        assert bot_api.sent() == []
    finally:
        release.set()
        other.join()
        ticking.join()


def test_publishing_twice_at_once(setup, bot_api):
    owner, product, content = setup

    def publish():
        return publications.publish_now(owner, product.pk, content.pk, ip=None, version=1).status

    results = race(publish, publish)
    assert len(bot_api.sent()) == 1, results


def _stoppers(owner, product, content):
    return {
        "edit": lambda: services.edit(owner, product.pk, content.pk, version=1, body="New."),
        "unschedule": lambda: approval.unschedule(
            owner, product.pk, content.pk, ip=None, version=1
        ),
        "pause": lambda: agent.pause(owner, product.pk, ip=None),
    }


@pytest.mark.parametrize("stop", ["edit", "unschedule", "pause"])
def test_a_stop_against_a_dispatch(setup, bot_api, monkeypatch, stop):
    owner, product, content = setup
    publication_id = taken(setup)
    hold(monkeypatch, approval, "publishable")
    results = race(sending(publication_id), doing(_stoppers(owner, product, content)[stop]))
    publication = Publication.objects.get()
    if not bot_api.sent():
        # The stop came first.
        assert results[1] == "done"
        assert publication.status == ("scheduled" if stop == "pause" else "cancelled")
        return
    # The send came first: the post that left is the approved one, and the row says so.
    assert publication.status == "published"
    assert b"release pages" in bot_api.sent()[0][1]
    if stop == "pause":
        assert results[1] == "done"
        attempt = PublicationAttempt.objects.get()
        assert attempt.started_at <= AgentState.objects.get().paused_at
    else:
        assert results[1] in ("publication_in_progress", "post_published")
        assert Content.objects.get().current_version == 1


@pytest.mark.parametrize("stop", ["edit", "unschedule"])
def test_a_stop_after_dispatching_began_is_refused(setup, bot_api, monkeypatch, stop):
    owner, product, content = setup
    publication_id = taken(setup)
    real, refused = telegram.call, []

    def stop_then_send(*args, **kwargs):
        try:
            _stoppers(owner, product, content)[stop]()
        except APIError as error:
            refused.append(error.code)
        return real(*args, **kwargs)

    monkeypatch.setattr(telegram, "call", stop_then_send)
    dispatch.send(publication_id)
    assert refused == ["publication_in_progress"]
    assert Publication.objects.get().status == "published"
    assert Content.objects.get().current_version == 1


def _task_post(owner, product):
    task = tasks.create(
        owner,
        product.pk,
        ip=None,
        title="Publish",
        type="publishing",
        assignee_type="user",
        channel="telegram",
    )
    content = services.create(owner, product.pk, title="T", body="Task text.", task_id=task.pk)
    publication = due(schedule(owner, product, content))
    Publication.objects.filter(pk=publication.pk).update(status="validating")
    return task, str(publication.pk)


def _cancel(owner, product, task):
    def run():
        tasks.cancel(
            owner,
            product.pk,
            task.pk,
            ip=None,
            version=Task.objects.get(pk=task.pk).version,
            scope="task",
        )
        return "cancelled"

    return run


def test_cancelling_the_task_against_a_dispatch(setup, bot_api, monkeypatch):
    owner, product, _ = setup
    task, publication_id = _task_post(owner, product)
    hold(monkeypatch, approval, "publishable")
    results = race(sending(publication_id), _cancel(owner, product, task))
    publication = Publication.objects.get()
    if not bot_api.sent():
        assert results[1] == "cancelled" and publication.status == "cancelled"
    else:
        assert results[1] != "cancelled" and publication.status == "published"
        assert Task.objects.get(pk=task.pk).status == "completed"


def test_an_answer_that_comes_after_it_was_called_lost(setup, bot_api, monkeypatch):
    publication_id = taken(setup)
    real = telegram.call

    def slow(*args, **kwargs):
        sent = real(*args, **kwargs)
        age_attempt()
        dispatch.tick()
        assert Publication.objects.get().status == "uncertain"
        return sent

    monkeypatch.setattr(telegram, "call", slow)
    dispatch.send(publication_id)
    assert Publication.objects.get().status == "published"
    assert len(bot_api.sent()) == 1


def test_a_pause_waits_for_the_checks_in_progress(setup, bot_api, monkeypatch):
    """A pause cannot land between the check for it and the writing of the attempt."""
    owner, product, _ = setup
    publication_id = taken(setup)
    real, paused, seen = approval.publishable, Event(), []

    def pause():
        agent.pause(owner, product.pk, ip=None)
        paused.set()
        connection.close()

    thread = Thread(target=pause)

    def pause_meanwhile(content):
        thread.start()
        seen.append(paused.wait(timeout=1))
        return real(content)

    monkeypatch.setattr(approval, "publishable", pause_meanwhile)
    dispatch.send(publication_id)
    thread.join(timeout=10)
    assert seen == [False] and paused.is_set()
