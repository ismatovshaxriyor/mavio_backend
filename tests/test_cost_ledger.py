"""The record of what AI costs: who was asked, at what price, and that it can be recomputed."""

from decimal import Decimal
from io import StringIO
from threading import Barrier, Thread

import pytest
from django.core.management import call_command
from django.db import DatabaseError, connection, transaction
from pydantic import BaseModel

from apps.ai import check
from apps.ai import client as ai
from apps.ai.errors import ProviderUnavailable
from apps.ai.models import AIModel, Job, ProviderCredential
from apps.ai.pricing import Price, Rates
from apps.ai.types import Usage, UserMessage
from apps.usage import services
from apps.usage.models import PlatformRecord, UsageRecord, UsageReservation
from tests import ai_fake
from tests.helpers import make_user, make_workspace
from tests.usage_helpers import PRICES, estimate, make_spend, pay

pytestmark = pytest.mark.django_db

WIRE = ai_fake.WIRES["openai"]


class Answer(BaseModel):
    ok: bool


@pytest.fixture
def workspace():
    return make_workspace(make_user())


def recompute():
    """The command; returns (failed, what it said)."""
    out, failed = StringIO(), False
    try:
        call_command("check_usage_costs", stdout=out)
    except SystemExit as error:
        failed = bool(error.code)
    return failed, out.getvalue()


def ask(workspace, job=Job.CHECKING):
    call = ai.Call(workspace, "fast-extract", "content_generation", job=job)
    return ai.generate_structured(call, Answer, [UserMessage("Hi")])


def test_a_record_holds_who_was_asked_and_the_price_applied(provider, workspace):
    provider.queue(WIRE.text('{"ok": true}'))
    ask(workspace)

    record = UsageRecord.objects.get()
    credential = ProviderCredential.objects.get()
    assert (record.adapter, record.credential_id, record.credential_name) == (
        "openai",
        credential.pk,
        "openai",
    )
    rates = (record.input_rate, record.output_rate, record.cache_read_rate, record.cache_write_rate)
    assert rates == (2, 10, Decimal("0.1"), Decimal("2.5"))
    assert record.job == Job.CHECKING and record.fallback is False
    assert record.duration_ms is not None and record.cost_cap is None and record.cost > 0
    # The price changes and the credential goes: the record still says what was charged.
    AIModel.objects.update(input_price=999)
    credential.delete()
    record.refresh_from_db()
    assert (record.credential_name, record.input_rate) == ("openai", 2)
    assert recompute()[0] is False


def test_empty_cache_prices_are_stored_as_what_was_charged(provider, workspace):
    AIModel.objects.update(
        cache_read_price=None,
        cache_write_price=None,
        long_prompt_threshold=1,
        long_input_price=7,
        long_output_price=20,
    )
    provider.queue(WIRE.text('{"ok": true}'))
    ask(workspace)

    record = UsageRecord.objects.get()
    assert (record.input_rate, record.cache_read_rate, record.cache_write_rate) == (7, 7, 7)
    assert record.output_rate == 20
    assert recompute()[0] is False


@pytest.mark.django_db(transaction=True)
def test_a_capped_estimate_says_so_and_can_be_recomputed(workspace):
    # 100 tokens reserved for, 9000 characters seen: far more than was held.
    with pytest.raises(RuntimeError):
        with services.metered(make_spend(workspace), estimate("0.2"), PRICES) as meter:
            meter.output_characters = 9000
            raise RuntimeError

    record = UsageRecord.objects.get()
    assert record.cost == record.cost_cap == Decimal("0.2")
    assert record.output_tokens == 3000
    assert recompute() == (False, "1 checked, 0 differ, 0 without rates.\n")


@pytest.mark.django_db(transaction=True)
def test_an_answer_from_an_unexpected_model_keeps_the_rates_it_was_charged_at(workspace):
    dearer = Price(Rates(Decimal(3000), Decimal(3000)))
    prices = {**PRICES, "model-b": dearer}
    with services.metered(make_spend(workspace), estimate("5"), prices) as meter:
        meter.attempts = [("model-z", Usage(output=100))]

    record = UsageRecord.objects.get()
    assert (record.model_id, record.output_rate, record.cost) == ("model-z", 3000, Decimal("0.3"))
    assert record.fallback is True  # another model than the one asked answered
    assert recompute()[0] is False


@pytest.mark.django_db(transaction=True)
def test_a_swept_reservation_keeps_its_price_and_job(workspace):
    spend = make_spend(workspace, job=Job.PLAN, adapter="gemini", credential_name="G")
    services.reserve(spend, estimate("1"), PRICES["model-a"])
    UsageReservation.objects.update(expires_at="2000-01-01T00:00:00Z")

    assert services.settle_expired() == 1

    record = UsageRecord.objects.get()
    assert (record.job, record.adapter, record.credential_name) == (Job.PLAN, "gemini", "G")
    assert (record.input_rate, record.cost, record.duration_ms) == (1000, Decimal("0.1"), None)
    assert recompute()[0] is False


def test_the_command_finds_a_wrong_cost_and_counts_the_old_rows(workspace):
    common = {
        "workspace": workspace,
        "product_scoped": False,
        "operation": "chat",
        "alias": "fast-extract",
        "model_id": "m",
        "month": "2026-01-01",
        "status": "recorded",
        "input_tokens": 1_000_000,
    }
    UsageRecord.objects.create(**common, cost=5)  # from before rates were kept
    assert recompute() == (False, "0 checked, 0 differ, 1 without rates.\n")

    wrong = UsageRecord.objects.create(
        **common, cost=3, input_rate=2, output_rate=2, cache_read_rate=2, cache_write_rate=2
    )
    failed, said = recompute()
    assert failed and f"UsageRecord {wrong.pk}: recorded 3.00000000, computed 2.00000000" in said


NEW_COLUMNS = {
    "job": "chat",
    "adapter": "gemini",
    "credential_id": "00000000-0000-0000-0000-000000000001",
    "credential_name": "other",
    "input_rate": 1,
    "output_rate": 1,
    "cache_read_rate": 1,
    "cache_write_rate": 1,
    "cost_cap": 1,
    "duration_ms": 1,
    "fallback": True,
    "image_rate": 1,
    "per_image_rate": 1,
    "image_tokens": 1,
    "images": 1,
}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("column", NEW_COLUMNS)
def test_the_new_columns_cannot_be_changed(workspace, column):
    pay(workspace, "1")

    with pytest.raises(DatabaseError, match="append-only"), transaction.atomic():
        UsageRecord.objects.update(**{column: NEW_COLUMNS[column]})


def test_platform_records_cannot_be_changed_or_removed(db):
    PlatformRecord.objects.create(model_id="m", cost=1, status="recorded")

    for change in (
        lambda: PlatformRecord.objects.update(cost=0),
        lambda: PlatformRecord.objects.all().delete(),
    ):
        with pytest.raises(DatabaseError, match="append-only"), transaction.atomic():
            change()
    assert PlatformRecord.objects.get().cost == 1


def test_a_credential_check_is_platform_spending(provider):
    for reply in (
        WIRE.text("ready"),
        WIRE.text('{"ok": true}'),
        WIRE.tool_call("ping", {"ok": True}),
        WIRE.stream(["1", " 2"]),
    ):
        provider.queue(reply)
    credential = ProviderCredential.objects.get()

    check.run(credential)

    credential.refresh_from_db()
    records = PlatformRecord.objects.all()
    assert len(records) == len(provider.requests) == 4
    assert {(r.credential_id, r.adapter, r.status) for r in records} == {
        (credential.pk, "openai", "recorded")
    }
    total = sum(r.cost for r in records)
    assert total > 0 and credential.check_result["cost_usd"] == f"{total:.6f}"
    assert not UsageRecord.objects.exists()
    assert recompute()[0] is False


@pytest.mark.parametrize("status, recorded", [(500, ["estimated"]), (401, [])])
def test_a_check_that_fails_is_recorded_when_it_may_have_been_billed(provider, status, recorded):
    provider.queue(WIRE.error(status))

    check.run(ProviderCredential.objects.get())

    assert list(PlatformRecord.objects.values_list("status", flat=True)) == recorded


@pytest.mark.django_db(transaction=True)
def test_calls_at_the_same_moment_are_each_recorded(provider, workspace):
    jobs = [Job.CHECKING, Job.WRITING, Job.PLAN, Job.CHAT] * 2
    for _ in jobs:
        provider.queue(WIRE.text('{"ok": true}'))
    gate, failed = Barrier(len(jobs)), []

    def one(job):
        try:
            gate.wait(timeout=10)
            ask(workspace, job)
        except Exception as error:  # reported by the main thread
            failed.append(error)
        finally:
            connection.close()

    threads = [Thread(target=one, args=(job,)) for job in jobs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert not failed
    assert sorted(UsageRecord.objects.values_list("job", flat=True)) == sorted(jobs)
    assert not UsageReservation.objects.exists()
    assert recompute() == (False, "8 checked, 0 differ, 0 without rates.\n")


def test_a_request_that_is_certainly_free_leaves_nothing(provider, workspace):
    provider.queue(WIRE.error(503))
    with pytest.raises(ProviderUnavailable):
        ask(workspace)

    assert not UsageRecord.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_an_answer_that_broke_off_is_capped_and_says_so(workspace):
    attempts = [("model-a", Usage(input=150)), ("model-a", Usage(input=100))]
    with pytest.raises(ProviderUnavailable):
        with services.metered(make_spend(workspace), estimate("0.2"), PRICES):
            raise ProviderUnavailable("stream_cut", attempts=attempts, interrupted=True)

    records = UsageRecord.objects.order_by("-input_tokens")
    assert [(r.cost, r.cost_cap) for r in records] == [
        (Decimal("0.15"), None),
        (Decimal("0.05"), Decimal("0.05")),
    ]
    assert recompute()[0] is False
