"""One suite that all four adapters pass, each against its own wire format."""

from decimal import Decimal

import pytest
from pydantic import BaseModel, Field

from apps.ai import client as ai
from apps.ai import transport
from apps.ai.errors import (
    AINotConfigured,
    BadRequest,
    InvalidOutput,
    OutputTruncated,
    ProviderUnavailable,
    RateLimited,
    Refused,
)
from apps.ai.models import ProviderCredential
from apps.ai.types import ModelTurn, Result, Tool, ToolResult, ToolResults, Usage, UserMessage
from apps.usage.models import UsageRecord, UsageReservation
from tests import ai_fake
from tests.helpers import make_user, make_workspace

pytestmark = pytest.mark.django_db

USAGE = {
    "anthropic": Usage(100, 40, 10, 30),
    "openai": Usage(100, 40, 10, 30),
    "gemini": Usage(100, 40, 0, 30),
    "openai_compatible": Usage(100, 40, 10, 30),
}
# (100*2 + 30*10 + 40*0.1 + 10*2.5) / 1e6, without the write on Gemini
COST = {
    "anthropic": Decimal("0.000529"),
    "openai": Decimal("0.000529"),
    "gemini": Decimal("0.000504"),
    "openai_compatible": Decimal("0.000529"),
}


class Post(BaseModel):
    title: str
    tags: list[str]
    note: str | None = None


class Search(BaseModel):
    query: str


SEARCH = Tool("search", "Search the knowledge base.", Search)
GOOD = '{"title": "Launch", "tags": ["a"], "note": null}'


@pytest.fixture(params=list(ai_fake.WIRES))
def wired(request, monkeypatch, settings):
    with ai_fake.serve() as provider:
        model = ai_fake.connect(request.param, provider, monkeypatch, settings)
        yield ai_fake.WIRES[request.param], provider, model


@pytest.fixture
def call(db):
    workspace = make_workspace(make_user())
    return ai.Call(workspace, "reasoning-standard", "content_generation", job="writing")


def ask(call, text="Write a post"):
    return ai.generate_structured(call, Post, [UserMessage(text)], system="You write posts.")


def test_structured_output(wired, call):
    wire, provider, model = wired
    provider.queue(wire.text(GOOD))
    result = ask(call)
    assert result.data == Post(title="Launch", tags=["a"])
    assert result.stop_reason == "end" and result.model == model.model_id
    assert result.usage == USAGE[wire.name]
    path, headers, body = provider.requests[0]
    assert path.startswith(wire.path)
    assert ai_fake.KEY in headers.get("authorization", "") + headers.get("x-goog-api-key", "")
    assert "additionalProperties" in str(body) and body["model"] == model.model_id
    record = UsageRecord.objects.get()
    assert (record.cost, record.status) == (COST[wire.name], "recorded")
    assert (record.operation, record.alias) == ("content_generation", "reasoning-standard")
    assert not UsageReservation.objects.exists()


def test_streaming(wired, call):
    wire, provider, _ = wired
    provider.queue(wire.stream(["Hel", "lo"]))
    *deltas, result = list(ai.stream_text(call, [UserMessage("Hi")]))
    assert deltas == ["Hel", "lo"]
    assert isinstance(result, Result) and result.text == "Hello"
    assert result.usage == USAGE[wire.name]
    assert UsageRecord.objects.get().cost == COST[wire.name]


def test_a_tool_call_and_its_follow_up(wired, call):
    wire, provider, model = wired
    provider.queue(wire.tool_call("search", {"query": "pricing"}), wire.text("Found it"))
    history = [UserMessage("What does it cost?")]
    first = ai.run_tools(call, history, [SEARCH], system="Be brief.")
    assert first.stop_reason == "tool_calls"
    [tool_call] = first.tool_calls
    assert tool_call.input == Search(query="pricing")
    assert first.turn.model_ref == str(model.pk)

    # The turn survives storage as JSON and goes back exactly as the model sent it.
    turn = ModelTurn.from_dict(first.turn.as_dict())
    results = ToolResults((ToolResult(tool_call.id, "search", "29 USD"),))
    second = ai.run_tools(call, [*history, turn, results], [SEARCH], system="Be brief.")
    assert second.stop_reason == "end" and second.text == "Found it"

    one, two = provider.bodies()
    key = {"openai": "input", "gemini": "input"}.get(wire.name, "messages")
    sent_before, sent_after = one[key], two[key]
    assert sent_after[: len(sent_before)] == sent_before
    assert one.get("tools") == two.get("tools")
    replayed = sent_after[len(sent_before) :]
    if wire.name in ("anthropic", "openai_compatible"):
        assert replayed[0] == {"role": "assistant", **_as_message(turn)}
    else:
        assert replayed[: len(turn.data)] == turn.data
    assert wire.state_marker in str(replayed)
    assert "29 USD" in str(replayed[-1])
    assert UsageRecord.objects.count() == 2


def _as_message(turn):
    if isinstance(turn.data[0], dict) and "type" in turn.data[0]:
        return {"content": turn.data}
    return {name: value for name, value in turn.data[0].items() if name != "role"}


@pytest.mark.parametrize("arguments", [{"query": 5}, {}])
def test_wrong_tool_arguments_are_marked(wired, call, arguments):
    wire, provider, _ = wired
    provider.queue(wire.tool_call("search", arguments))
    [tool_call] = ai.run_tools(call, [UserMessage("x")], [SEARCH]).tool_calls
    assert tool_call.input is None


def test_an_unknown_tool_is_marked(wired, call):
    wire, provider, _ = wired
    provider.queue(wire.tool_call("publish", {"query": "x"}))
    [tool_call] = ai.run_tools(call, [UserMessage("x")], [SEARCH]).tool_calls
    assert tool_call.input is None


def test_a_refused_key(wired, call):
    wire, provider, model = wired
    provider.queue(wire.error(401))
    with pytest.raises(AINotConfigured):
        ask(call)
    credential = ProviderCredential.objects.get()
    assert credential.check_status == "failed"
    assert credential.check_result == {"error": "http_401"}
    assert len(provider.requests) == 1
    assert not UsageRecord.objects.exists() and not UsageReservation.objects.exists()


def test_rate_limit_with_retry_after(wired, call):
    wire, provider, _ = wired
    provider.queue(wire.error(429, headers={"retry-after": "17"}))
    with pytest.raises(RateLimited) as raised:
        ask(call)
    assert raised.value.retry_after == 17
    assert len(provider.requests) == 1  # no SDK retry
    assert not UsageRecord.objects.exists()


def test_server_error_is_recorded_as_estimated(wired, call):
    wire, provider, _ = wired
    provider.queue(wire.error(500))
    with pytest.raises(ProviderUnavailable) as raised:
        ask(call)
    assert str(raised.value) == "http_500"
    record = UsageRecord.objects.get()
    assert record.status == "estimated" and record.output_tokens == 0
    assert 0 < record.cost < Decimal("0.01")
    assert not UsageReservation.objects.exists()


@pytest.mark.parametrize("streaming", [False, True])
def test_timeout_is_not_free_and_not_the_whole_reservation(wired, call, monkeypatch, streaming):
    wire, provider, _ = wired
    monkeypatch.setattr(transport, "READ_TIMEOUT", 0.2)
    provider.queue(ai_fake.Reply({}, delay=2))
    with pytest.raises(ProviderUnavailable) as raised:
        if streaming:
            list(ai.stream_text(call, [UserMessage("x" * 300)]))
        else:
            ask(call, "x" * 300)
    assert raised.value.code == "timeout"
    assert len(provider.requests) == 1
    record = UsageRecord.objects.get()
    assert record.status == "estimated" and record.input_tokens >= 100
    assert 0 < record.cost < Decimal("0.01")


def test_a_redirect_is_not_followed(wired, call):
    wire, provider, _ = wired
    with ai_fake.serve() as other:
        provider.queue(ai_fake.Reply({}, status=307, headers={"Location": other.url + "/x"}))
        with pytest.raises(ProviderUnavailable):
            ask(call)
        assert other.requests == []


def test_refusal(wired, call):
    wire, provider, _ = wired
    provider.queue(wire.refusal())
    with pytest.raises(Refused) as raised:
        ask(call)
    assert "REFUSAL-EXPLANATION" not in repr(raised.value)
    records = list(UsageRecord.objects.values_list("status", flat=True))
    # Gemini answers a safety block with an error and no usage.
    assert records == (["estimated"] if wire.name == "gemini" else ["partial"])


def test_truncation(wired, call):
    wire, provider, _ = wired
    provider.queue(wire.truncated())
    with pytest.raises(OutputTruncated) as raised:
        ask(call)
    assert raised.value.usage == USAGE[wire.name]
    record = UsageRecord.objects.get()
    assert (record.status, record.cost) == ("partial", COST[wire.name])


@pytest.mark.parametrize("text", ["not json", '{"title": 1, "tags": []}'])
def test_invalid_output(wired, call, text):
    wire, provider, _ = wired
    provider.queue(wire.text(text), wire.text(text))
    with pytest.raises(InvalidOutput) as raised:
        ask(call)
    assert str(raised.value) == "schema_mismatch"
    assert len(provider.requests) == 2  # one repair, never a third
    assert [r.status for r in UsageRecord.objects.all()] == ["partial", "partial"]


class Short(BaseModel):
    title: str = Field(max_length=5)


def test_a_broken_constraint_gets_one_repair(wired, call):
    wire, provider, model = wired
    provider.queue(wire.text('{"title": "Much too long"}'), wire.text('{"title": "Short"}'))
    result = ai.generate_structured(call, Short, [UserMessage("Name it")], system="Be brief.")
    assert result.data.title == "Short"
    first, second = provider.bodies()
    # The model was told of the limit, and is told what was wrong with its answer.
    assert "At most 5 characters." in str(first)
    key = {"openai": "input", "gemini": "input"}.get(wire.name, "messages")
    before, after = first[key], second[key]
    assert after[: len(before)] == before and len(after) == len(before) + 2
    answer, repair = after[len(before) :]
    assert "Much too long" in str(answer) and "title: String should have at most 5" in str(repair)
    # Our message ends the history, so nothing is prefilled.
    if wire.name == "gemini":
        assert (answer["type"], repair["type"]) == ("model_output", "user_input")
    else:
        assert (answer["role"], repair["role"]) == ("assistant", "user")
    assert second["model"] == first["model"] == model.model_id
    assert [r.status for r in UsageRecord.objects.order_by("created_at")] == [
        "partial",
        "recorded",
    ]
    assert not UsageReservation.objects.exists()


def test_an_empty_answer_is_repaired_with_a_non_empty_turn(wired, call):
    wire, provider, _ = wired
    provider.queue(wire.text(""), wire.text(GOOD))
    assert ask(call).data.title == "Launch"
    key = {"openai": "input", "gemini": "input"}.get(wire.name, "messages")
    assert "{}" in str(provider.bodies()[1][key][-2])


@pytest.mark.parametrize("failure", ["quiet", "cut"])
def test_a_stream_that_breaks_is_paid_for_what_was_seen(wired, call, monkeypatch, failure):
    wire, provider, _ = wired
    monkeypatch.setattr(transport, "READ_TIMEOUT", 0.3)
    reply = wire.broken_stream(["word " * 60, "more " * 60])
    reply.stall = 2 if failure == "quiet" else 0
    provider.queue(reply)
    received = []
    with pytest.raises(ProviderUnavailable) as raised:
        for item in ai.stream_text(call, [UserMessage("x" * 300)]):
            received.append(item)
    assert raised.value.code == ("timeout" if failure == "quiet" else "stream_cut")
    assert len("".join(received)) == 600
    record = UsageRecord.objects.get()
    assert record.status == "estimated" and record.output_tokens == 200
    # 200 tokens out at 10 and at least 100 in at 2, per million
    assert Decimal("0.0022") <= record.cost < Decimal("0.01")
    assert not UsageReservation.objects.exists()


def test_a_model_that_is_not_found(wired, call, log_output):
    wire, provider, model = wired
    provider.queue(wire.model_not_found())
    with pytest.raises(AINotConfigured):
        ask(call)
    [entry] = [e for e in log_output() if e["level"] == "ERROR"]
    assert str(model.pk) in entry["message"] and "PROVIDER-MESSAGE" not in log_output.raw()
    assert ProviderCredential.objects.get().check_status == ""
    assert len(provider.requests) == 1
    assert not UsageRecord.objects.exists() and not UsageReservation.objects.exists()


def assert_credential_alerted(model, log_output, code):
    credential = ProviderCredential.objects.get()
    assert (credential.check_status, credential.check_result) == ("failed", {"error": code})
    [entry] = [e for e in log_output() if e["level"] == "ERROR"]
    assert str(credential.pk) in entry["message"]
    assert "PROVIDER-MESSAGE" not in log_output.raw()
    assert not UsageRecord.objects.exists() and not UsageReservation.objects.exists()


CREDIT = {
    "anthropic": "http_402",
    "openai": "credit_balance_exhausted",
    "gemini": "http_402",
    "openai_compatible": "insufficient_quota",
}


def test_exhausted_credit_alerts_the_administrator(wired, call, log_output):
    wire, provider, model = wired
    provider.queue(wire.out_of_credit())
    with pytest.raises(AINotConfigured):
        ask(call)
    assert_credential_alerted(model, log_output, CREDIT[wire.name])


@pytest.mark.parametrize(
    "adapter,reply,code",
    [
        ("anthropic", lambda w: w.spend_cap(), "enforced_spend_limit_reached"),
        (
            "anthropic",
            lambda w: w.spend_cap("contract_spend_limit_reached"),
            "contract_spend_limit_reached",
        ),
        ("anthropic", lambda w: w.own_spend_limit(), "spend_limit_reached"),
        *[
            ("openai", lambda w, c=code: w.out_of_credit(c), code)
            for code in (
                "organization_spend_limit_exceeded",
                "project_spend_limit_exceeded",
                "api_key_spend_limit_exceeded",
                "organization_usage_limit_exceeded",
            )
        ],
        ("openai", lambda w: w.out_of_credit("a_new_code"), "insufficient_quota"),
    ],
)
def test_every_documented_spending_stop(
    adapter, reply, code, monkeypatch, settings, call, log_output
):
    wire = ai_fake.WIRES[adapter]
    with ai_fake.serve() as provider:
        model = ai_fake.connect(adapter, provider, monkeypatch, settings)
        provider.queue(reply(wire))
        with pytest.raises(AINotConfigured):
            ask(call)
    assert_credential_alerted(model, log_output, code)


def test_bad_request(wired, call):
    wire, provider, _ = wired
    provider.queue(wire.error(400))
    with pytest.raises(BadRequest) as raised:
        ask(call)
    assert str(raised.value) == "http_400"
    assert not UsageRecord.objects.exists() and not UsageReservation.objects.exists()


def test_a_response_of_the_wrong_shape(wired, call):
    wire, provider, _ = wired
    provider.queue(ai_fake.Reply({"unexpected": True}))
    with pytest.raises((ProviderUnavailable, InvalidOutput)):
        ask(call)
    assert UsageRecord.objects.get().status == "estimated"


ENVIRONMENT = [
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_PROFILE",
    "OPENAI_API_KEY",
    "OPENAI_ADMIN_KEY",
    "OPENAI_ORG_ID",
    "OPENAI_PROJECT_ID",
    "GOOGLE_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_CLOUD_PROJECT",
    "GOOGLE_CLOUD_LOCATION",
]


def test_nothing_of_the_environment_reaches_a_request(wired, call, monkeypatch):
    wire, provider, _ = wired
    with ai_fake.serve() as elsewhere:
        for name in ENVIRONMENT:
            monkeypatch.setenv(name, f"ENVIRONMENT-{name}")
        for name in ("ANTHROPIC_CUSTOM_HEADERS", "OPENAI_CUSTOM_HEADERS"):
            monkeypatch.setenv(name, "X-Leak: ENVIRONMENT-HEADER\nAuthorization: ENVIRONMENT")
        for name in (
            "ANTHROPIC_BASE_URL",
            "OPENAI_BASE_URL",
            "GOOGLE_GEMINI_BASE_URL",
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
        ):
            monkeypatch.setenv(name, elsewhere.url)
        monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
        monkeypatch.setenv("GOOGLE_GENAI_API_VERSION", "v9")
        provider.queue(wire.text(GOOD), wire.stream(["ok"]))
        ask(call)
        list(ai.stream_text(call, [UserMessage("Hi")]))
        assert elsewhere.requests == []
    for path, headers, body in provider.requests:
        assert path.startswith(wire.path)
        assert "ENVIRONMENT" not in f"{path} {headers} {body}"
        assert ai_fake.KEY in headers.get("authorization", "") + headers.get("x-goog-api-key", "")
