"""A model per job: which models answer a (alias, job), and that every call names its job."""

from contextlib import contextmanager

import pytest
from django.db import IntegrityError, transaction
from pydantic import BaseModel

from apps.agent import pipelines
from apps.ai import client as ai
from apps.ai import router
from apps.ai.errors import AINotConfigured
from apps.ai.models import Alias, Job, ModelRoute
from apps.ai.types import UserMessage
from apps.core.errors import APIError
from apps.usage.models import UsageRecord
from tests import ai_fake
from tests.helpers import make_user, make_workspace

pytestmark = pytest.mark.django_db

FAST = "fast-extract"
GENERAL, SPECIAL = ai_fake.WIRES["openai"], ai_fake.WIRES["anthropic"]


class Answer(BaseModel):
    ok: bool


def model(adapter="openai", model_id="general", **values):
    credential = ai_fake.make_credential(adapter, name=f"{adapter}-{model_id}")
    return ai_fake.make_model(credential, model_id, **values)


def route(model, job="", position=10, alias=FAST):
    return ModelRoute.objects.create(alias=alias, job=job, model=model, position=position)


def names(job, capability="structured_output", alias=FAST):
    return [found.model_id for found in router.candidates(alias, capability, job)]


def test_the_jobs_own_models_come_first_and_none_twice():
    general, second, own = model(), model(model_id="second"), model(model_id="own")
    route(general, position=10)
    route(second, position=20)
    route(own, Job.WRITING, position=20)
    route(second, Job.WRITING, position=10)

    assert names(Job.WRITING) == ["second", "own", "general"]
    # Another job sees nothing of it: the general route, as before there were jobs.
    assert names(Job.CHAT) == ["general", "second"]
    assert names(Job.WRITING, alias=Alias.REASONING) == []


def test_a_job_model_without_the_capability_leaves_the_general_route():
    route(model())
    route(model(model_id="no-tools", tools="no"), Job.CHAT)

    assert names(Job.CHAT, "tools") == ["general"]
    assert names(Job.CHAT) == ["no-tools", "general"]


def test_a_job_can_have_models_of_its_own_only():
    route(model(), Job.PLAN, alias=Alias.REASONING)

    router.Failover(Alias.REASONING, "structured_output", Job.PLAN)
    with pytest.raises(AINotConfigured):
        router.Failover(Alias.REASONING, "structured_output", Job.STRATEGY)


def test_readiness_uses_the_same_rule():
    from apps.agent import services

    product = None  # not reached before the models are checked, pause aside
    route(model(), Job.PLAN, alias=Alias.REASONING)
    plan, content = pipelines.find("generate_weekly_plan"), pipelines.find("generate_content")

    with _not_paused():
        services._check_can_start(product, plan)
        with pytest.raises(APIError) as refused:
            services._check_can_start(product, content)
    assert refused.value.code == "ai_not_configured"


@contextmanager
def _not_paused():
    from apps.agent import lifecycle

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(lifecycle, "is_paused", lambda product: False)
        yield


@pytest.mark.parametrize(
    "name, job",
    [
        ("analyze_product", Job.ANALYSIS),
        ("generate_strategy", Job.STRATEGY),
        ("revise_strategy_section", Job.STRATEGY),
        ("generate_weekly_plan", Job.PLAN),
        ("generate_content", Job.WRITING),
        ("revise_content", Job.REVISING),
        ("chat_turn", Job.CHAT),
        ("weekly_report", Job.REPORT),
    ],
)
def test_every_pipeline_states_its_job(name, job):
    found = pipelines.find(name)

    assert found is not None and found.job == job


@pytest.mark.parametrize("general, own", [(10, 10), (10, 20)])
def test_one_model_and_one_place_per_alias_and_job(general, own):
    first, second = model(), model(model_id="second")
    route(first, position=general)
    # The same model and place are free for a job of its own.
    route(first, Job.CHAT, position=own)

    for job, position in (("", general), (Job.CHAT, own)):
        for taken, place in ((second, position), (first, position + 1)):
            with pytest.raises(IntegrityError), transaction.atomic():
                route(taken, job, place)


def test_a_call_cannot_be_made_without_a_job():
    with pytest.raises(TypeError):
        ai.Call(None, FAST, "chat")
    with pytest.raises(ValueError):
        ai.Call(None, FAST, "chat", job="something")


@pytest.fixture
def two_servers(monkeypatch, settings):
    """The job's own Claude model, and a general OpenAI model behind it."""
    with ai_fake.serve() as general, ai_fake.serve() as special:
        monkeypatch.setitem(ai_fake.transport.BASE_URLS, "openai", general.url + "/v1")
        monkeypatch.setitem(ai_fake.transport.BASE_URLS, "anthropic", special.url)
        route(model("openai", "gpt-general"))
        route(model("anthropic", "claude-own"), Job.WRITING)
        yield general, special


@pytest.mark.parametrize("down", [False, True])
def test_a_call_is_answered_and_recorded_by_its_job(two_servers, down):
    general, special = two_servers
    call = ai.Call(make_workspace(make_user()), FAST, "content_generation", job=Job.WRITING)
    special.queue(SPECIAL.error(429) if down else SPECIAL.text('{"ok": true}'))
    general.queue(GENERAL.text('{"ok": true}'))

    result = ai.generate_structured(call, Answer, [UserMessage("Hi")])

    record = UsageRecord.objects.get()
    assert result.model == record.model_id == ("gpt-general" if down else "claude-own")
    assert (record.job, record.fallback) == (Job.WRITING, down)
    assert record.adapter == ("openai" if down else "anthropic")
