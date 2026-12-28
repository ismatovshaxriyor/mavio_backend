"""Workers and requests racing each other on real PostgreSQL."""

import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import timedelta
from threading import Barrier, BrokenBarrierError

import pytest
from django.db import IntegrityError, connection
from django.utils import timezone

from apps.agent import engine, lifecycle, pipelines, services
from apps.agent.models import CHAT_TURN, AgentRun, RunStage
from apps.chat import services as chat
from apps.chat.models import Message, Proposal
from apps.core.errors import APIError
from apps.intelligence.models import Fact
from apps.tasks.models import Task
from tests.helpers import make_product, make_user, make_workspace
from tests.product_helpers import make_fact, make_run

pytestmark = pytest.mark.django_db(transaction=True)


def race(*calls):
    """Run the calls at the same moment; returns each result or the APIError code."""
    barrier = Barrier(len(calls))

    def run(call):
        try:
            barrier.wait(timeout=10)
            return call()
        except APIError as error:
            return error.code
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return [future.result() for future in [pool.submit(run, call) for call in calls]]


def hold(monkeypatch, module, name, parties=2):
    """Stretch the gap after a check until both threads are in it. With the lock only one can
    be: it gives up waiting and goes on alone."""
    inside = Barrier(parties)
    real = getattr(module, name)

    def wait_then_call(*args, **kwargs):
        with suppress(BrokenBarrierError):
            inside.wait(timeout=0.5)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, wait_then_call)


@pytest.fixture
def executed(monkeypatch):
    """A pipeline whose stages note that they ran."""
    ran = []

    def stage(name, apply=None):
        def run(context):
            ran.append(name)
            time.sleep(0.05)
            return pipelines.Outcome(f"Did {name}.", {}, apply=apply)

        return pipelines.Stage(name, name, run)

    def write(product):
        time.sleep(0.3)
        make_fact(product)

    pipelines.find("analyze_product")
    monkeypatch.setitem(
        pipelines._registry,
        "sample",
        pipelines.Pipeline(
            name="sample",
            usage_operation="reporting",
            stages=(stage("one"), stage("two", write)),
            prompt_version=1,
            approval_note="",
            aliases=(),
            job="analysis",
            title=lambda product, input: "Sample",
            prepare=lambda product, input: None,
        ),
    )
    return ran


@pytest.fixture
def setup(executed):
    owner = make_user()
    return owner, make_product(make_workspace(owner))


def start(owner, product):
    return services.start(owner, product.pk, "sample", input={}, trigger="manual")


@pytest.fixture
def queued(setup, monkeypatch):
    """A run whose message has not reached a worker yet."""
    with monkeypatch.context() as patch:
        patch.setattr(services, "_dispatch", lambda run: None)
        return start(*setup)


def test_two_workers_cannot_take_the_same_run(queued, monkeypatch):
    hold(monkeypatch, lifecycle, "is_paused")
    results = race(lambda: engine.claim(queued.pk), lambda: engine.claim(queued.pk))
    assert [token is not None for token in results].count(True) == 1


def test_a_duplicate_delivery_runs_no_stage_twice(queued, executed):
    race(*[lambda: engine.execute(queued.pk)] * 3)
    assert executed == ["one", "two"]
    queued.refresh_from_db()
    assert queued.status == "completed" and Fact.objects.count() == 1


def test_a_delivery_during_a_stage_changes_nothing(queued, executed):
    def second_delivery():
        deadline = time.monotonic() + 5
        while not executed and time.monotonic() < deadline:
            time.sleep(0.005)
        engine.execute(queued.pk)

    race(lambda: engine.execute(queued.pk), second_delivery)
    assert executed == ["one", "two"]
    assert AgentRun.objects.get().status == "completed"


def test_parallel_starts_give_one_run(setup, monkeypatch):
    monkeypatch.setattr(services, "_dispatch", lambda run: None)
    hold(monkeypatch, services, "_limit_starts")
    results = race(lambda: start(*setup), lambda: start(*setup))
    assert sorted(type(result).__name__ for result in results) == ["AgentRun", "str"]
    assert "run_in_progress" in results and AgentRun.objects.count() == 1


def test_the_database_alone_refuses_a_second_active_run(setup, monkeypatch):
    """Without the product lock both pass the check; the constraint still holds."""
    from contextlib import contextmanager

    from django.db import transaction

    from apps.workspaces.access import get_product_or_404

    @contextmanager
    def unlocked(user, product_id, permission, **kwargs):
        with transaction.atomic():
            product = get_product_or_404(user, product_id)
            yield product

    monkeypatch.setattr(services, "product_write", unlocked)
    monkeypatch.setattr(services, "_dispatch", lambda run: None)
    hold(monkeypatch, services, "_limit_starts")
    results = race(lambda: start(*setup), lambda: start(*setup))
    assert "run_in_progress" in results and AgentRun.objects.count() == 1


def test_a_cancel_and_the_last_write_never_both_happen(setup, queued):
    """The cancel arrives while the last stage is writing."""
    owner, product = setup
    token = engine.claim(queued.pk)
    AgentRun.objects.filter(pk=queued.pk).update(status="queued", lease_token=None)
    assert token

    def cancel():
        # Wait until the writing has begun.
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if RunStage.objects.filter(run=queued, name="two", status="running").exists():
                break
            time.sleep(0.01)
        time.sleep(0.15)
        services.cancel(owner, product.pk, queued.pk)
        return "cancelled"

    _, outcome = race(lambda: engine.execute(queued.pk), cancel)
    queued.refresh_from_db()
    if outcome == "cancelled":
        assert queued.status == "cancelled" and not Fact.objects.exists()
    else:
        assert outcome == "run_finished"
        assert queued.status == "completed" and Fact.objects.count() == 1


def test_a_worker_that_lost_its_run_writes_nothing(setup, queued):
    token = engine.claim(queued.pk)
    stage, context = engine._begin_stage(queued.pk, token)
    AgentRun.objects.update(lease_expires_at=timezone.now() - timedelta(seconds=1))
    services.recover_runs()
    # Retried and taken by another worker.
    AgentRun.objects.filter(pk=queued.pk).update(status="queued")
    other = engine.claim(queued.pk)
    assert other != token

    engine._complete_stage(context, stage, pipelines.Outcome("Late.", {"late": True}))
    engine._fail(context, stage, RuntimeError())
    assert engine._begin_stage(queued.pk, token) is None
    with pytest.raises(engine.Stopped), context.writing():
        pass
    stage.refresh_from_db()
    assert stage.summary == "" and stage.result is None
    assert AgentRun.objects.get().status == "running"


def test_the_lease_is_renewed_while_a_stage_runs(queued, settings):
    # Long enough for a busy machine to be late with a beat, and the stage is longer still.
    settings.AGENT_LEASE_SECONDS = 2
    token = engine.claim(queued.pk)
    with engine._heartbeat(queued.pk, token):
        time.sleep(2.5)
        services.recover_runs()
        queued.refresh_from_db()
        assert queued.status == "running" and queued.lease_expires_at > timezone.now()


def test_only_chat_turns_may_run_beside_each_other():
    pipelines.find("analyze_product")
    assert [p.name for p in pipelines._registry.values() if p.concurrent] == [CHAT_TURN]


@pytest.mark.parametrize(
    "operation",
    [
        "analyze_product",
        "generate_content",
        "revise_content",
        "generate_strategy",
        "generate_weekly_plan",
        "revise_strategy_section",
        "weekly_report",
    ],
)
def test_two_workers_cannot_both_make_an_active_run(operation):
    """Past every check, straight into the table: the database still keeps one."""
    product = make_product(make_workspace(make_user()))
    assert pipelines.find(operation) is not None

    def insert(number):
        def run():
            try:
                make_run(product, operation=operation, status="queued", number=number)
                return "made"
            except IntegrityError as error:
                assert "agent_one_active_run" in str(error)
                return "refused"

        return run

    assert sorted(race(insert(1), insert(2))) == ["made", "refused"]


def test_chat_turns_of_one_product_run_beside_each_other():
    product = make_product(make_workspace(make_user()))
    for number in (1, 2):
        make_run(product, operation=CHAT_TURN, status="running", number=number)
    assert AgentRun.objects.count() == 2


def test_two_messages_at_once_make_one_turn(provider, monkeypatch):
    owner = make_user()
    product = make_product(make_workspace(owner))
    conversation = chat.create(owner, product.pk)
    monkeypatch.setattr(chat.agent, "_dispatch", lambda run: None)
    hold(monkeypatch, chat, "_attached")

    def ask():
        chat.send(owner, product.pk, conversation.pk, text="hi")
        return "sent"

    assert sorted(race(ask, ask)) == ["sent", "turn_in_progress"]
    assert AgentRun.objects.count() == 1 and conversation.messages.count() == 2


def test_clicks_at_once_make_one_thing(monkeypatch):
    owner = make_user()
    product = make_product(make_workspace(owner))
    conversation = chat.create(owner, product.pk)
    message = Message.objects.create(conversation=conversation, number=1, role="assistant")
    card = Proposal.objects.create(
        message=message,
        kind="task",
        data={"title": "Once", "type": "research", "assignee_type": "user"},
        fingerprint="0" * 64,
    )
    hold(monkeypatch, chat.proposals, "edited")

    def click():
        return chat.confirm(owner, card.pk, fields={}, ip=None).result["id"]

    first, second = race(click, click)
    assert first == second and Task.objects.count() == 1
