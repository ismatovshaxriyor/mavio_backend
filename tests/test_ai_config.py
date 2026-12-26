"""Schemas, prices, base URLs, the catalogue, the admin and the credential check."""

import json
import socket
from decimal import Decimal

import pytest
from django.contrib.admin.models import LogEntry
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from pydantic import BaseModel, Field

from apps.ai import catalogue, check, endpoints, services, tasks
from apps.ai.models import AIModel, ModelRoute, ProviderCredential
from apps.ai.pricing import Price
from apps.ai.schema import json_schema
from apps.ai.types import ModelTurn, Usage, UserMessage
from apps.core import crypto
from tests import ai_fake
from tests.helpers import make_user

pytestmark = pytest.mark.django_db


# Schema


def test_the_schema_every_provider_accepts():
    class Item(BaseModel):
        format: str = Field("x", min_length=1, pattern="x")
        default: int | None = Field(None, ge=0)

    class Root(BaseModel):
        items: list[Item] = Field(max_length=3)

    schema = json_schema(Root)
    item = schema["$defs"]["Item"]
    # Property names that happen to be keywords stay.
    assert item["required"] == ["format", "default"]
    assert item["additionalProperties"] is False and schema["additionalProperties"] is False
    # The constraints are gone as keywords and are told in words instead.
    assert item["properties"]["format"] == {
        "title": "Format",
        "type": "string",
        "description": "At least 1 characters. Must match the pattern x.",
    }
    number, null = item["properties"]["default"]["anyOf"]
    assert number == {"type": "integer", "description": "At least 0."} and null == {"type": "null"}
    assert schema["properties"]["items"]["description"] == "At most 3 items."
    assert "minLength" not in json.dumps(schema) and "maxItems" not in json.dumps(schema)


def test_a_free_form_mapping_is_refused():
    class Bad(BaseModel):
        values: dict[str, int]

    with pytest.raises(ValueError):
        json_schema(Bad)


def test_content_is_not_in_reprs():
    assert "secret" not in repr(UserMessage("secret")) + repr(ModelTurn("1", ["secret"]))


# Prices


def test_cost_and_the_long_prompt_tier():
    price = Price.of(catalogue.known("anthropic", "claude-haiku-5-5"))
    assert price.cost(Usage(input=100_000, output=1000)) == Decimal("0.0105")
    # The tier is chosen by the whole prompt, cached tokens included, and covers all of it.
    assert price.cost(Usage(input=1, cache_read=100_000, output=1000)) == Decimal("0.0075005")
    assert price.highest_cost(100_000, 0) == Decimal("0.0125")  # the cache write price
    assert price.highest_cost(100_001, 0) == Decimal("0.06250063")


def test_a_missing_cache_price_counts_as_input():
    price = Price.of(catalogue.known("gemini", "gemini-4-carbon"))
    assert price.cost(Usage(cache_write=1_000_000)) == Decimal("4")


def test_the_catalogue_prices():
    prices = {
        m.model_id: (m.input_price, m.output_price, m.cache_read_price, m.cache_write_price)
        for m in catalogue.MODELS
    }
    d = Decimal
    assert prices == {
        "claude-opus-5-6": (d("4"), d("20"), d("0.20"), d("5")),
        "claude-haiku-5-5": (d("0.10"), d("0.50"), d("0.01"), d("0.125")),
        "claude-opus-4-8": (d("5"), d("25"), d("0.50"), d("6.25")),
        "gpt-6.2-sol": (d("2"), d("10"), d("0.10"), d("2.50")),
        "gpt-6-luna": (d("0.10"), d("0.50"), d("0.01"), d("0.125")),
        "gemini-4-carbon": (d("4"), d("20"), d("0.20"), None),
        "gemini-3.5-flash-lite": (d("0.30"), d("2.50"), d("0.03"), None),
        # Image models: to be confirmed on the provider's page before first use.
        "gemini-nano-banana-3": (d("1.50"), d("7.50"), None, None),
        "gemini-3.1-flash-lite-image": (d("0.25"), d("1.50"), None, None),
    }
    images = {m.model_id: (m.image_output_price, m.image_max_tokens) for m in catalogue.MODELS}
    assert images["gemini-nano-banana-3"] == (d("30"), 1120)
    assert images["gemini-3.1-flash-lite-image"] == (d("30"), 1120)


def order(alias):
    return list(
        ModelRoute.objects.filter(alias=alias)
        .order_by("position")
        .values_list("model__model_id", flat=True)
    )


@pytest.mark.parametrize("sequence", [("gemini", "openai", "anthropic"), ("openai",)])
def test_adding_the_known_models(sequence):
    for adapter in sequence:
        services.add_known_models(ai_fake.make_credential(adapter))
    assert not AIModel.objects.filter(enabled=True).exists()
    for alias, models in catalogue.DEFAULT_ROUTES.items():
        expected = [m for m in models if AIModel.objects.filter(model_id=m).exists()]
        assert order(alias) == expected


def test_adding_twice_or_for_a_second_credential_keeps_the_routes():
    first = ai_fake.make_credential("anthropic")
    assert len(services.add_known_models(first)) == 3
    assert services.add_known_models(first) == []
    services.add_known_models(ai_fake.make_credential("anthropic", name="second"))
    assert AIModel.objects.count() == 6 and ModelRoute.objects.count() == 2


def test_an_unpriced_model_is_neither_enabled_nor_routed():
    credential = ai_fake.make_credential("openai")
    with pytest.raises(IntegrityError):
        ai_fake.make_model(credential, input_price=None)


def test_an_unpriced_route_is_invalid():
    model = ai_fake.make_model(ai_fake.make_credential("openai"), input_price=None, enabled=False)
    with pytest.raises(ValidationError):
        ModelRoute(alias="fast-extract", model=model, position=1).full_clean()


# Base URLs


@pytest.fixture
def dns(monkeypatch):
    table = {"public.example": ["93.184.215.14"], "inside.example": ["93.184.215.14", "10.0.0.1"]}

    def resolve(host, port):
        if host in table:
            return table[host]
        raise socket.gaierror

    monkeypatch.setattr(
        endpoints, "POLICY", endpoints.safe_http.Policy(resolve=resolve, ports=range(1, 65536))
    )


@pytest.mark.parametrize(
    "url,allowed",
    [
        ("https://public.example/v1", True),
        ("https://public.example:8443/v1", True),
        ("http://public.example/v1", False),
        ("https://inside.example/v1", False),
        ("https://unknown.example/v1", False),
        ("https://127.0.0.1/v1", False),
        ("https://[::1]/v1", False),
        ("https://169.254.169.254/latest", False),
        ("https://user@public.example/v1", False),
        ("https://public.example/v1?key=1", False),
        ("ftp://public.example", False),
        ("http://localhost:11434/v1", False),
    ],
)
def test_base_urls(dns, url, allowed):
    assert endpoints.is_allowed_base_url(url) is allowed


def test_local_servers_are_listed_exactly(dns, settings):
    settings.AI_ALLOWED_LOCAL_BASE_URLS = ["http://localhost:11434/v1"]
    assert endpoints.is_allowed_base_url("http://localhost:11434/v1")
    assert not endpoints.is_allowed_base_url("http://localhost:11434/v2")


# Admin


@pytest.fixture
def admin_client(client):
    user = make_user("root@example.com")
    user.is_staff = user.is_superuser = True
    user.save()
    client.force_login(user)
    return client


ADD = "/admin/ai/providercredential/add/"


def form(**values):
    return {"adapter": "openai", "name": "Main", "base_url": "", "enabled": "on", **values}


def change_url(credential):
    return f"/admin/ai/providercredential/{credential.pk}/change/"


def test_a_key_goes_in_and_never_comes_out(admin_client, log_output):
    response = admin_client.post(ADD, form(api_key=ai_fake.KEY))
    assert response.status_code == 302, response.content
    credential = ProviderCredential.objects.get()
    assert crypto.decrypt(credential.encrypted_key) == ai_fake.KEY
    assert ai_fake.KEY not in credential.encrypted_key and credential.key_last4 == "••••cdef"
    pages = [
        ADD,
        change_url(credential),
        "/admin/ai/providercredential/",
        f"{change_url(credential)[:-7]}history/",
        f"/admin/ai/providercredential/{credential.pk}/delete/",
    ]
    for url in pages:
        content = admin_client.get(url).content.decode()
        assert ai_fake.KEY not in content and credential.encrypted_key not in content, url
    # A rejected form does not echo it either.
    rejected = admin_client.post(change_url(credential), form(name="", api_key=ai_fake.KEY))
    assert rejected.status_code == 200 and ai_fake.KEY not in rejected.content.decode()
    history = json.dumps(list(LogEntry.objects.values()), default=str)
    assert ai_fake.KEY not in history + log_output.raw() + str(credential)


def test_an_empty_key_keeps_the_stored_one(admin_client):
    admin_client.post(ADD, form(api_key=ai_fake.KEY))
    credential = ProviderCredential.objects.get()
    ProviderCredential.objects.update(check_status="ok", check_result={"models": {}})
    admin_client.post(change_url(credential), form(name="Renamed", api_key=""))
    credential.refresh_from_db()
    assert credential.name == "Renamed" and credential.check_status == "ok"
    admin_client.post(change_url(credential), form(api_key="test-key-another-0000"))
    credential.refresh_from_db()
    assert crypto.decrypt(credential.encrypted_key) == "test-key-another-0000"
    assert credential.check_status == "" and credential.check_result is None


@pytest.mark.parametrize(
    "values",
    [
        {"api_key": ""},
        {"api_key": "k" * 20, "base_url": "https://public.example/v1"},
        {"api_key": "k" * 20, "adapter": "openai_compatible"},
        {"api_key": "k" * 20, "adapter": "openai_compatible", "base_url": "https://10.0.0.1/v1"},
    ],
)
def test_invalid_credentials(admin_client, values):
    assert admin_client.post(ADD, form(**values)).status_code == 200
    assert not ProviderCredential.objects.exists()


def test_a_new_base_url_needs_the_key_again(admin_client, dns):
    values = form(adapter="openai_compatible", base_url="https://public.example/v1")
    admin_client.post(ADD, {**values, "api_key": ai_fake.KEY})
    credential = ProviderCredential.objects.get()
    ProviderCredential.objects.update(check_status="ok")
    moved = {**values, "base_url": "https://public.example/v2", "api_key": ""}
    assert admin_client.post(change_url(credential), moved).status_code == 200
    admin_client.post(change_url(credential), {**moved, "api_key": ai_fake.KEY})
    credential.refresh_from_db()
    assert credential.base_url.endswith("/v2") and credential.check_status == ""


def act(admin_client, path, action, *objects):
    data = {"action": action, "_selected_action": [str(o.pk) for o in objects]}
    return admin_client.post(path, data, follow=True)


def test_admin_actions(admin_client, deliver, monkeypatch):
    queued = []
    monkeypatch.setattr(tasks.check_credential, "delay", lambda *args: queued.append(args))
    credential = ai_fake.make_credential("anthropic")
    path = "/admin/ai/providercredential/"
    act(admin_client, path, "add_known_models", credential)
    assert AIModel.objects.count() == 3 and queued == []
    with deliver():
        act(admin_client, path, "run_check", credential)
    assert queued == [(str(credential.pk),)]  # the id and nothing else
    act(admin_client, "/admin/ai/aimodel/", "enable", *AIModel.objects.all())
    assert AIModel.objects.filter(enabled=True).count() == 3
    act(admin_client, "/admin/ai/aimodel/", "disable", *AIModel.objects.all())
    assert not AIModel.objects.filter(enabled=True).exists()
    for url in ("/admin/ai/aimodel/", "/admin/ai/modelroute/", "/admin/ai/aimodel/add/"):
        assert admin_client.get(url).status_code == 200, url


def test_staff_without_permission_see_nothing(client):
    user = make_user("staff@example.com")
    user.is_staff = True
    user.save()
    client.force_login(user)
    assert client.get("/admin/ai/providercredential/").status_code == 403


# The check


def test_the_check(monkeypatch, settings, log_output):
    wire = ai_fake.WIRES["openai_compatible"]
    with ai_fake.serve() as server:
        model = ai_fake.connect(
            "openai_compatible",
            server,
            monkeypatch,
            settings,
            structured_output="unknown",
            tools="unknown",
            streaming="unknown",
            enabled=False,
        )
        server.queue(
            wire.text("ready"),
            wire.error(400),  # no structured output
            wire.tool_call("ping", {"ok": True}),
            wire.error(503),  # an outage says nothing about streaming
        )
        tasks.check_credential(str(model.credential_id))
        assert all(body["max_tokens"] == 2048 for body in server.bodies())
    model.refresh_from_db()
    assert (model.structured_output, model.tools, model.streaming) == ("no", "yes", "unknown")
    credential = model.credential
    credential.refresh_from_db()
    assert credential.check_status == "ok" and credential.checked_at
    assert credential.check_result == {
        "models": {
            "local-model": {
                "connection": "ok",
                "structured_output": "BadRequest: http_400",
                "tools": "ok",
                "streaming": "ProviderUnavailable: http_503",
            }
        },
        "cost_usd": "0.001058",
    }
    assert "0.001058" in log_output.raw()
    assert ai_fake.KEY not in log_output.raw() + json.dumps(credential.check_result)


@pytest.mark.parametrize("adapter", list(ai_fake.WIRES))
def test_the_check_passes_every_adapter(monkeypatch, settings, adapter):
    wire = ai_fake.WIRES[adapter]
    with ai_fake.serve() as server:
        model = ai_fake.connect(adapter, server, monkeypatch, settings, tools="unknown")
        server.queue(
            wire.text("ready"),
            wire.text('{"ok": true}'),
            wire.tool_call("ping", {"ok": True}),
            wire.stream(["1", "2"]),
        )
        check.run(model.credential)
    credential = ProviderCredential.objects.get()
    assert set(credential.check_result["models"][model.model_id].values()) == {"ok"}
    assert credential.check_status == "ok"


def test_the_check_of_a_refused_key(monkeypatch, settings):
    wire = ai_fake.WIRES["openai"]
    with ai_fake.serve() as server:
        model = ai_fake.connect("openai", server, monkeypatch, settings)
        server.queue(wire.error(401))
        check.run(model.credential)
        assert len(server.requests) == 1
    credential = ProviderCredential.objects.get()
    assert credential.check_status == "failed"
    assert credential.check_result["error"] == "InvalidCredential: http_401"


def test_a_credential_without_models_is_not_asked():
    credential = ai_fake.make_credential("openai")
    check.run(credential)
    credential.refresh_from_db()
    assert credential.check_result == {
        "models": {},
        "cost_usd": "0.000000",
        "error": "no_priced_models",
    }
