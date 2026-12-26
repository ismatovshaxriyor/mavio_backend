"""Which model is asked, and what happens when it cannot answer."""

import logging
from decimal import Decimal

import pytest
from django.contrib import admin
from django.core.cache import cache
from pydantic import BaseModel
from redis.exceptions import ConnectionError as RedisConnectionError

from apps.ai import breaker, check
from apps.ai import client as ai
from apps.ai.errors import (
    AINotConfigured,
    BadRequest,
    InvalidOutput,
    ModelNotFound,
    OutputTruncated,
    ProviderUnavailable,
    RateLimited,
    Refused,
)
from apps.ai.models import AIModel, ModelRoute, ProviderCredential
from apps.ai.types import Tool, ToolResult, ToolResults, UserMessage
from apps.usage.models import UsageRecord, UsageReservation
from tests import ai_fake
from tests.helpers import make_user, make_workspace

pytestmark = pytest.mark.django_db

MESSAGES = [UserMessage("Hi")]
FIRST, SECOND = ai_fake.WIRES["openai"], ai_fake.WIRES["anthropic"]


class Answer(BaseModel):
    ok: bool


@pytest.fixture
def call(db):
    return ai.Call(make_workspace(make_user()), "fast-extract", "product_analysis", job="analysis")


@pytest.fixture
def two(monkeypatch, settings):
    """An OpenAI model first and a Claude model second, each on its own server."""
    with ai_fake.serve() as first, ai_fake.serve() as second:
        primary = ai_fake.connect("openai", first, monkeypatch, settings)
        fallback = ai_fake.make_model(ai_fake.make_credential("anthropic"), "claude-haiku-5-5")
        monkeypatch.setitem(ai_fake.transport.BASE_URLS, "anthropic", second.url)
        ai_fake.route(fallback, 20)
        yield first, second, primary, fallback


def ask(call):
    return ai.generate_structured(call, Answer, MESSAGES)


@pytest.mark.parametrize("status", [429, 500, 503])
def test_the_next_model_takes_over_an_outage(two, call, status):
    first, second, _, fallback = two
    first.queue(FIRST.error(status))
    second.queue(SECOND.text('{"ok": true}'))
    result = ask(call)
    assert result.data.ok and result.model == fallback.model_id
    assert not UsageReservation.objects.exists()
    # A server error may have been billed: the failed attempt is recorded apart.
    expected = ["estimated", "recorded"] if status == 500 else ["recorded"]
    assert sorted(UsageRecord.objects.values_list("status", flat=True)) == expected


def test_the_last_error_when_every_model_is_down(two, call):
    first, second, *_ = two
    first.queue(FIRST.error(500))
    second.queue(SECOND.error(429))
    with pytest.raises(RateLimited):
        ask(call)


@pytest.mark.parametrize(
    "reply,error",
    [
        ("refusal", Refused),
        ("truncated", OutputTruncated),
        (400, BadRequest),
        ("invalid", InvalidOutput),
    ],
)
def test_these_never_reach_another_vendor(two, call, reply, error):
    first, second, *_ = two
    if reply == "invalid":
        first.queue(FIRST.text("nonsense"), FIRST.text("nonsense"))
    elif reply == 400:
        first.queue(FIRST.error(400))
    else:
        first.queue(getattr(FIRST, reply)())
    with pytest.raises(error):
        ask(call)
    assert second.requests == []


def test_a_refused_key_alerts_and_goes_on(two, call, log_output):
    first, second, primary, _ = two
    first.queue(FIRST.error(403))
    second.queue(SECOND.text('{"ok": true}'))
    assert ask(call).data.ok
    credential = primary.credential
    credential.refresh_from_db()
    assert credential.check_status == "failed"
    [entry] = [e for e in log_output() if e["level"] == "ERROR"]
    assert str(credential.pk) in entry["message"]


@pytest.mark.parametrize("reply", ["model_not_found", "out_of_credit"])
def test_the_next_model_takes_over_what_needs_an_administrator(two, call, reply):
    first, second, primary, fallback = two
    first.queue(getattr(FIRST, reply)())
    second.queue(SECOND.text('{"ok": true}'))
    assert ask(call).model == fallback.model_id
    primary.credential.refresh_from_db()
    assert primary.credential.check_status == ("" if reply == "model_not_found" else "failed")


def test_a_missing_model_leaves_its_credential_in_use(two, call):
    first, second, primary, _ = two
    sibling = ai_fake.make_model(primary.credential, "gpt-6-luna")
    ai_fake.route(sibling, 15)
    first.queue(FIRST.model_not_found(), FIRST.text('{"ok": true}'))
    assert ask(call).model == "gpt-6-luna" and second.requests == []


def test_a_missing_model_ends_a_pinned_loop(two, call, log_output):
    first, second, primary, _ = two
    tool = Tool("check", "Check.", Answer)
    first.queue(FIRST.tool_call("check", {"ok": True}))
    step = ai.run_tools(call, MESSAGES, [tool])
    history = [*MESSAGES, step.turn, ToolResults((ToolResult("call_1", "check", "done"),))]
    first.queue(FIRST.model_not_found())
    with pytest.raises(ModelNotFound):
        ai.run_tools(call, history, [tool])
    assert second.requests == [] and str(primary.pk) in log_output.raw()


def test_a_failed_repair_goes_nowhere_else_and_still_alerts(two, call):
    first, second, primary, _ = two
    first.queue(FIRST.text("nonsense"), FIRST.out_of_credit())
    with pytest.raises(InvalidOutput):
        ask(call)
    assert second.requests == []
    primary.credential.refresh_from_db()
    assert primary.credential.check_status == "failed"


def test_a_stream_falls_back_only_before_its_first_delta(two, call):
    first, second, *_ = two
    first.queue(FIRST.error(503))
    second.queue(SECOND.stream(["yes"]))
    assert list(ai.stream_text(call, MESSAGES))[:-1] == ["yes"]

    cache.clear()
    cut = FIRST.stream(["a", "b"])
    cut.events = cut.events[:-1]  # no `response.completed`
    first.queue(cut)
    received = []
    with pytest.raises(ProviderUnavailable):
        for item in ai.stream_text(call, MESSAGES):
            received.append(item)
    assert received == ["a", "b"] and len(second.requests) == 1
    assert UsageRecord.objects.order_by("created_at").last().status == "estimated"


def test_a_consumer_that_stops_still_pays(two, call):
    first, *_ = two
    first.queue(FIRST.stream(["word " * 30, "more"]))
    events = ai.stream_text(call, MESSAGES)
    next(events)
    events.close()
    record = UsageRecord.objects.get()
    assert record.status == "estimated" and record.output_tokens == 50 and record.cost > 0
    assert not UsageReservation.objects.exists()


def test_a_tool_loop_keeps_its_model(two, call):
    first, second, *_ = two
    tool = Tool("check", "Check.", Answer)
    first.queue(FIRST.tool_call("check", {"ok": True}))
    step = ai.run_tools(call, MESSAGES, [tool])
    history = [*MESSAGES, step.turn, ToolResults((ToolResult("call_1", "check", "done"),))]
    first.queue(FIRST.error(503))
    with pytest.raises(ProviderUnavailable):
        ai.run_tools(call, history, [tool])
    assert second.requests == []


def test_a_disabled_model_ends_its_loop(two, call):
    first, _, primary, _ = two
    tool = Tool("check", "Check.", Answer)
    first.queue(FIRST.tool_call("check", {"ok": True}))
    step = ai.run_tools(call, MESSAGES, [tool])
    primary.enabled = False
    primary.save()
    with pytest.raises(AINotConfigured):
        ai.run_tools(call, [*MESSAGES, step.turn], [tool])


@pytest.mark.parametrize(
    "change",
    [
        {"enabled": False},
        {"input_price": None, "enabled": False},
        {"structured_output": "no"},
    ],
)
def test_only_usable_models_are_asked(two, call, change):
    first, second, primary, _ = two
    type(primary).objects.filter(pk=primary.pk).update(**change)
    second.queue(SECOND.text('{"ok": true}'))
    assert ask(call).data.ok
    assert first.requests == []


@pytest.mark.parametrize("field", ["enabled", "workspace"])
def test_only_mavios_own_enabled_credentials(two, call, field):
    first, second, primary, _ = two
    value = False if field == "enabled" else call.workspace
    ProviderCredential.objects.filter(pk=primary.credential_id).update(**{field: value})
    second.queue(SECOND.text('{"ok": true}'))
    assert ask(call).data.ok and first.requests == []


def test_nothing_configured(call):
    with pytest.raises(AINotConfigured) as raised:
        ask(call)
    assert raised.value.status_code == 503
    with pytest.raises(AINotConfigured):
        list(ai.stream_text(call, MESSAGES))


def test_the_order_is_the_route(two, call):
    first, second, primary, fallback = two
    ModelRoute.objects.filter(model=fallback).update(position=1)
    second.queue(SECOND.text('{"ok": true}'))
    assert ask(call).model == fallback.model_id and first.requests == []


def test_the_breaker_skips_a_failing_model(two, call):
    first, second, primary, _ = two
    for _ in range(breaker.FAILURES):
        first.queue(FIRST.error(503))
        second.queue(SECOND.text('{"ok": true}'))
        ask(call)
    second.queue(SECOND.text('{"ok": true}'))
    ask(call)
    assert len(first.requests) == breaker.FAILURES
    cache.clear()  # the window passed
    first.queue(FIRST.text('{"ok": true}'))
    assert ask(call).model == primary.model_id


def test_every_model_tripped(two, call):
    first, second, primary, fallback = two
    for model in (primary, fallback):
        for _ in range(breaker.FAILURES):
            breaker.failed(model.pk)
    with pytest.raises(ProviderUnavailable) as raised:
        ask(call)
    assert raised.value.code == "circuit_open"
    assert first.requests == second.requests == []


def test_without_redis_nothing_is_skipped(two, call, monkeypatch):
    def down(*args, **kwargs):
        raise RedisConnectionError

    for name in ("get", "add", "incr", "delete"):
        monkeypatch.setattr(breaker.cache, name, down)
    first, second, *_ = two
    for _ in range(breaker.FAILURES + 1):
        first.queue(FIRST.error(503))
        second.queue(SECOND.text('{"ok": true}'))
        assert ask(call).data.ok
    assert len(first.requests) == breaker.FAILURES + 1


def test_a_single_credential_is_enough(monkeypatch, settings, call):
    with ai_fake.serve() as server:
        ai_fake.connect("gemini", server, monkeypatch, settings)
        server.queue(ai_fake.WIRES["gemini"].text('{"ok": true}'))
        assert ask(call).data.ok


# Claude


@pytest.fixture
def claude(monkeypatch, settings):
    with ai_fake.serve() as server:
        model = ai_fake.connect(
            "anthropic", server, monkeypatch, settings, input_price="4", output_price="20"
        )
        yield server, model


def test_the_claude_request(claude, call):
    server, _ = claude
    server.queue(SECOND.text('{"ok": true}'))
    ai.generate_structured(call, Answer, MESSAGES, system="Stable instructions.")
    path, headers, body = server.requests[0]
    assert headers["anthropic-beta"] == "server-side-fallback-2026-07-01"
    assert body["fallbacks"] == [{"model": "claude-opus-4-8"}]
    assert body["output_config"]["effort"] == "medium"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert body["stream"] is True and body["max_tokens"] == 16_000
    for absent in ("thinking", "temperature", "top_p", "top_k", "tool_choice"):
        assert absent not in body
    assert [message["role"] for message in body["messages"]] == ["user"]


def test_haiku_has_no_server_side_fallback(monkeypatch, settings, call):
    with ai_fake.serve() as server:
        ai_fake.connect("anthropic", server, monkeypatch, settings, model_id="claude-haiku-5-5")
        server.queue(SECOND.text('{"ok": true}'))
        ask(call)
        _, headers, body = server.requests[0]
    assert "fallbacks" not in body and "anthropic-beta" not in headers


def _iteration(kind, model, output):
    return {
        "type": kind,
        "model": model,
        "input_tokens": 100,
        "output_tokens": output,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
    }


def _fallback_block(category):
    return {
        "type": "fallback",
        "from": {"model": "claude-opus-5-6"},
        "to": {"model": "claude-opus-4-8"},
        "trigger": {"type": "refusal", "category": category},
    }


@pytest.mark.parametrize("category,declined_is_billed", [("cyber", False), ("bio", True)])
def test_each_attempt_is_billed_at_its_own_price(claude, call, category, declined_is_billed):
    server, model = claude
    usage = SECOND.usage(
        input_tokens=100,
        cache_read_input_tokens=0,
        cache_creation_input_tokens=0,
        output_tokens=30,
        iterations=[
            _iteration("message", "claude-opus-5-6", 0),
            _iteration("fallback_message", "claude-opus-4-8", 30),
        ],
    )
    blocks = [_fallback_block(category), {"type": "text", "text": '{"ok": true}'}]
    server.queue(SECOND.message(blocks, usage=usage, model="claude-opus-4-8"))
    assert ask(call).data.ok
    costs = dict(UsageRecord.objects.values_list("model_id", "cost"))
    # Opus 4.8 from the catalogue: 100 * 5 + 30 * 25, per million
    assert costs.pop("claude-opus-4-8") == Decimal("0.00125")
    assert costs == ({"claude-opus-5-6": Decimal("0.0004")} if declined_is_billed else {})


def test_a_replayed_fallback_turn(claude, call):
    """The declined model's reasoning before the boundary is not sent back."""
    server, _ = claude
    tool = Tool("check", "Check.", Answer)
    blocks = [
        SECOND.thought(),
        {"type": "text", "text": "Partial"},
        _fallback_block("cyber"),
        {"type": "tool_use", "id": "toolu_1", "name": "check", "input": {"ok": True}},
    ]
    server.queue(SECOND.message(blocks, "tool_use", model="claude-opus-4-8"))
    step = ai.run_tools(call, MESSAGES, [tool])
    assert [block["type"] for block in step.turn.data] == ["text", "fallback", "tool_use"]
    assert step.turn.data[1]["from"] == {"model": "claude-opus-5-6"}


@pytest.mark.parametrize("category,cost", [("cyber", 0), ("bio", 1)])
def test_a_refusal_before_any_output(claude, call, category, cost):
    server, _ = claude
    details = {"type": "refusal", "category": category}
    usage = SECOND.usage(output_tokens=0)
    server.queue(SECOND.message([], "refusal", usage=usage, details=details))
    with pytest.raises(Refused) as raised:
        ask(call)
    assert raised.value.code == category
    assert UsageRecord.objects.count() == cost and not UsageReservation.objects.exists()


@pytest.mark.parametrize("recovers", [True, False])
def test_an_unenforced_schema_is_sent_once_more(claude, call, recovers):
    server, _ = claude
    broken = SECOND.message([{"type": "text", "text": "{"}], "schema_enforcement_failed")
    server.queue(broken, SECOND.text('{"ok": true}') if recovers else broken)
    if recovers:
        assert ask(call).data.ok
    else:
        with pytest.raises(InvalidOutput):
            ask(call)
    assert server.bodies()[0] == server.bodies()[1] and len(server.requests) == 2
    assert UsageRecord.objects.count() == 2


@pytest.mark.parametrize(
    "kind,error", [("overloaded_error", ProviderUnavailable), ("rate_limit_error", RateLimited)]
)
def test_an_error_inside_a_claude_stream(claude, call, kind, error):
    server, _ = claude
    reply = SECOND.stream(["a"])
    body = {"type": "error", "error": {"type": kind, "message": "x"}}
    reply.events = [*reply.events[:3], ("error", body)]
    server.queue(reply)
    with pytest.raises(error):
        list(ai.stream_text(call, MESSAGES))
    assert UsageRecord.objects.get().input_tokens > 0


# Compatible services


@pytest.fixture
def local(monkeypatch, settings):
    with ai_fake.serve() as server:
        model = ai_fake.connect(
            "openai_compatible", server, monkeypatch, settings, structured_output="no"
        )
        yield server, model


LOCAL = ai_fake.WIRES["openai_compatible"]


def test_json_is_asked_for_and_repaired_once(local, call):
    server, _ = local
    server.queue(LOCAL.text('{"ok": "maybe"}'), LOCAL.text('```json\n{"ok": true}\n```'))
    assert ask(call).data.ok
    first, second = server.bodies()
    assert "response_format" not in first
    assert "JSON Schema" in first["messages"][0]["content"]
    assert [m["role"] for m in second["messages"][-2:]] == ["assistant", "user"]
    assert second["messages"][-2]["content"] == '{"ok": "maybe"}'
    assert "ok:" in second["messages"][-1]["content"]
    statuses = UsageRecord.objects.order_by("created_at").values_list("status", flat=True)
    assert list(statuses) == ["partial", "recorded"]


def test_a_second_bad_answer_ends_it(local, call):
    server, _ = local
    server.queue(LOCAL.text("no"), LOCAL.text("still no"))
    with pytest.raises(InvalidOutput):
        ask(call)
    assert len(server.requests) == 2


def test_tools_and_streaming_have_to_be_proven(local, call):
    server, model = local
    type(model).objects.filter(pk=model.pk).update(tools="unknown", streaming="unknown")
    with pytest.raises(AINotConfigured):
        ai.run_tools(call, MESSAGES, [Tool("check", "Check.", Answer)])
    with pytest.raises(AINotConfigured):
        list(ai.stream_text(call, MESSAGES))


def test_an_answer_without_usage_is_estimated(local, call):
    server, _ = local
    server.queue(LOCAL.completion({"role": "assistant", "content": '{"ok": true}'}, usage=False))
    assert ask(call).data.ok
    assert UsageRecord.objects.get().status == "estimated"


def test_the_address_is_checked_again_before_use(local, call, settings, caplog):
    server, _ = local
    settings.AI_ALLOWED_LOCAL_BASE_URLS = []
    logging.getLogger("apps.ai.router")
    with pytest.raises(ProviderUnavailable) as raised:
        ask(call)
    assert raised.value.code == "base_url_not_allowed" and server.requests == []


@pytest.mark.parametrize("failure", ["refused", "missing"])
def test_a_refused_credential_or_missing_model_is_not_asked_again_at_once(two, call, failure):
    first, second, primary, _ = two
    first.queue(FIRST.error(401) if failure == "refused" else FIRST.model_not_found())
    for _ in range(2):
        second.queue(SECOND.text('{"ok": true}'))
        ask(call)
    assert len(first.requests) == 1
    cache.clear()  # the time passed
    first.queue(FIRST.text('{"ok": true}'))
    assert ask(call).model == primary.model_id


def test_nothing_left_to_ask_is_not_configured(two, call):
    first, second, *_ = two
    first.queue(FIRST.error(401))
    second.queue(SECOND.model_not_found())
    with pytest.raises(AINotConfigured):
        ask(call)
    with pytest.raises(AINotConfigured):
        ask(call)
    assert len(first.requests) == len(second.requests) == 1


@pytest.mark.parametrize("change", ["credential", "model", "enable", "check"])
def test_a_change_or_a_successful_check_asks_again(two, call, admin_client, change, monkeypatch):
    first, second, primary, _ = two
    breaker.trip(primary.credential_id if change != "model" else primary.pk)
    if change == "check":
        monkeypatch.setattr(check, "_check_model", _passing)
        check.run(primary.credential)
    elif change == "enable":
        url = "/admin/ai/aimodel/"
        data = {"action": "enable", "_selected_action": [str(primary.pk)]}
        assert admin_client.post(url, data).status_code == 302
    else:
        model_admin = admin.site._registry[
            ProviderCredential if change == "credential" else AIModel
        ]
        obj = primary.credential if change == "credential" else primary
        form = type("Form", (), {"cleaned_data": {}, "changed_data": []})
        model_admin.save_model(None, obj, form, True)
    first.queue(FIRST.text('{"ok": true}'))
    assert ask(call).model == primary.model_id


def _passing(probe, codes):
    codes["connection"] = "ok"
    return {}
