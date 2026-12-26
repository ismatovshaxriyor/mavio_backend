"""The budget: reserving and settling, the month, warnings, and what the API shows."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.ai.errors import InvalidCredential, ProviderUnavailable
from apps.ai.types import Usage
from apps.audit.models import AuditEvent
from apps.notifications.models import Notification
from apps.products import services as products
from apps.usage import periods, services, tasks
from apps.usage.errors import BudgetExceeded
from apps.usage.models import Budget, ProductBudget, UsageRecord, UsageReservation
from apps.workspaces import services as workspaces
from tests.helpers import (
    add_member,
    assert_error,
    client_for,
    make_product,
    make_user,
    make_workspace,
)
from tests.usage_helpers import PRICES, estimate, make_spend, pay, set_limit

pytestmark = pytest.mark.django_db


@pytest.fixture
def owner():
    return make_user()


@pytest.fixture
def workspace(owner):
    return make_workspace(owner)


def test_a_new_workspace_has_the_default_budget(owner, settings):
    settings.AI_DEFAULT_MONTHLY_BUDGET_USD = Decimal("12.50")
    workspace = workspaces.create_workspace(owner, name="New", ip=None).workspace
    assert workspace.budget.monthly_limit == Decimal("12.50")


def test_the_default_is_fifty_dollars(workspace):
    assert services.create_budget(workspace).monthly_limit == Decimal("50.00")


def test_reserve_call_settle(workspace):
    set_limit(workspace, "1")
    with services.metered(make_spend(workspace), estimate("0.9"), PRICES) as meter:
        held = UsageReservation.objects.get()
        assert held.amount == Decimal("0.9")
        with pytest.raises(BudgetExceeded):
            services.reserve(make_spend(workspace), estimate("0.2"), PRICES["model-a"])
        meter.attempts = [("model-a", Usage(input=10, output=20))]
    assert not UsageReservation.objects.exists()
    record = UsageRecord.objects.get()
    assert (record.cost, record.status) == (Decimal("0.03"), "recorded")


def test_what_does_not_fit_in_full_is_refused(workspace):
    set_limit(workspace, "1")
    pay(workspace, "0.5")
    with pytest.raises(BudgetExceeded) as raised:
        pay(workspace, "0.51")
    error = raised.value
    assert (error.status_code, error.code) == (402, "ai_budget_exceeded")
    assert error.details["scope"] == "workspace" and error.details["resets_at"].endswith("Z")
    assert "limit" not in error.details  # nobody is known to be allowed to see it
    pay(workspace, "0.5")
    with pytest.raises(BudgetExceeded):
        pay(workspace, "0")  # at 100% nothing starts


@pytest.mark.parametrize(
    "error,status",
    [
        (ProviderUnavailable("timeout"), "estimated"),
        (ProviderUnavailable("refused_connection", billed=False), None),
        (InvalidCredential("http_401", billed=False), None),
        (ProviderUnavailable("x", attempts=[("model-a", Usage(input=5))]), "partial"),
        (RuntimeError("boom"), "estimated"),
        (KeyboardInterrupt(), "estimated"),
    ],
)
def test_how_a_failed_call_settles(workspace, error, status):
    error_is_free = status is None
    with (
        pytest.raises(type(error)),
        services.metered(make_spend(workspace), estimate("5", 100), PRICES) as meter,
    ):
        meter.output_characters = 0 if error_is_free else 60
        raise error
    assert not UsageReservation.objects.exists()
    assert [r.status for r in UsageRecord.objects.all()] == ([status] if status else [])
    if status == "estimated":
        record = UsageRecord.objects.get()
        assert (record.input_tokens, record.output_tokens) == (100, 20)
        assert record.cost == Decimal("0.12")


def test_text_that_was_delivered_is_never_free(workspace):
    with (
        pytest.raises(ProviderUnavailable),
        services.metered(make_spend(workspace), estimate("5", 100), PRICES) as meter,
    ):
        meter.output_characters = 60
        raise ProviderUnavailable("x", billed=False)
    assert UsageRecord.objects.get().cost == Decimal("0.12")


@pytest.mark.parametrize(
    "reserved,characters,seen,output,cost",
    [
        ("5", 600, 0, 200, "0.21"),  # the text that was seen
        ("5", 0, 600, 200, "0.21"),  # ... also when nothing was passed on
        ("5", 0, 0, 1, "0.011"),  # what the provider had reported, at least
        ("0.05", 600, 0, 200, "0.05"),  # never more than was reserved
    ],
)
def test_a_broken_answer(workspace, reserved, characters, seen, output, cost):
    error = ProviderUnavailable(
        "stream_cut",
        attempts=[("model-a", Usage(input=10, output=1))],
        interrupted=True,
        seen_characters=seen,
    )
    with (
        pytest.raises(ProviderUnavailable),
        services.metered(make_spend(workspace), estimate(reserved), PRICES) as meter,
    ):
        meter.output_characters = characters
        raise error
    record = UsageRecord.objects.get()
    assert (record.input_tokens, record.output_tokens) == (10, output)
    assert (record.cost, record.status) == (Decimal(cost), "estimated")


def test_an_estimate_never_exceeds_the_reservation(workspace):
    with (
        pytest.raises(RuntimeError),
        services.metered(make_spend(workspace), estimate("0.05", 100), PRICES),
    ):
        raise RuntimeError
    assert UsageRecord.objects.get().cost == Decimal("0.05")


def test_dead_reservations_are_settled(workspace):
    set_limit(workspace, "1")
    services.reserve(make_spend(workspace), estimate("0.9", 100), PRICES["model-a"])
    live = services.reserve(make_spend(workspace), estimate("0.05"), PRICES["model-a"])
    UsageReservation.objects.exclude(pk=live.pk).update(expires_at=timezone.now())
    tasks.settle_expired_reservations()
    tasks.settle_expired_reservations()
    record = UsageRecord.objects.get()
    assert (record.cost, record.status, record.input_tokens) == (Decimal("0.1"), "estimated", 100)
    assert [r.pk for r in UsageReservation.objects.all()] == [live.pk]


def test_a_late_answer_after_the_sweep_is_still_counted(workspace):
    with services.metered(make_spend(workspace), estimate("0.5"), PRICES) as meter:
        UsageReservation.objects.update(expires_at=timezone.now())
        assert services.settle_expired() == 1
        meter.attempts = [("model-a", Usage(output=10))]
    assert UsageRecord.objects.count() == 2


def test_a_reservation_inside_a_transaction_is_refused(transactional_db):
    workspace = make_workspace(make_user())
    with transaction.atomic(), pytest.raises(RuntimeError):
        services.reserve(make_spend(workspace), estimate("1"), PRICES["model-a"])


def test_records_cannot_be_changed(workspace):
    pay(workspace, "1")
    for change in (
        lambda: UsageRecord.objects.update(cost=0),
        lambda: UsageRecord.objects.all().delete(),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()


def test_records_outlive_their_product(owner, workspace):
    product = make_product(workspace)
    pay(workspace, "1", product)
    services.reserve(make_spend(workspace, product), estimate("1"), PRICES["model-a"])
    products.delete_product(owner, product.pk, confirm_name=product.name, ip=None)
    record = UsageRecord.objects.get()
    assert (record.product, record.product_name, record.product_scoped) == (None, "LaunchKit", True)
    assert services.spent(workspace.pk, record.month) == 1


def test_a_product_cap(workspace):
    one, two = make_product(workspace), make_product(workspace, "Two")
    budget = set_limit(workspace, "10")
    ProductBudget.objects.create(budget=budget, product=one, monthly_limit=1)
    pay(workspace, "1", one)
    with pytest.raises(BudgetExceeded) as raised:
        pay(workspace, "0.001", one)
    assert raised.value.details == {
        "scope": "product",
        "product_id": str(one.pk),
        "resets_at": raised.value.details["resets_at"],
        "limit": "1.00",
        "spent": "1.00",
    }
    pay(workspace, "9", two)
    with pytest.raises(BudgetExceeded) as raised:
        pay(workspace, "1", two)
    assert raised.value.details["scope"] == "workspace"


def test_another_workspaces_product_is_a_programming_error(workspace):
    other = make_workspace(make_user("o@example.com"), "Other")
    with pytest.raises(ValueError):
        pay(workspace, "1", make_product(other))


# Warnings


def warnings(user):
    notes = Notification.objects.filter(recipient=user, category="budget").order_by("created_at")
    return [note.title for note in notes]


def test_warnings_are_sent_once(owner, workspace):
    admin = add_member(workspace, "admin@example.com", "admin").user
    set_limit(workspace, "10")
    pay(workspace, "7.99")
    assert warnings(owner) == []
    pay(workspace, "0.01")
    pay(workspace, "0.5")
    assert warnings(owner) == ["AI budget: 80% used"]
    pay(workspace, "1.5")
    assert len(warnings(owner)) == 3
    assert warnings(admin) == []  # only those who may manage the budget


def test_several_thresholds_at_once_and_a_raised_limit(owner, workspace):
    set_limit(workspace, "10")
    pay(workspace, "10")
    assert len(warnings(owner)) == 3
    client = client_for(owner)
    url = f"/api/v1/workspaces/{workspace.pk}/budget"
    for limit in ("12", "12"):
        client.put(url, {"monthly_limit": limit, "product_limits": []}, format="json")
    # 10 of 12 is past 80% of the new limit.
    assert len(warnings(owner)) == 4
    client.put(url, {"monthly_limit": "10", "product_limits": []}, format="json")
    assert len(warnings(owner)) == 4  # the old limit was already announced


def test_a_product_warning(owner, workspace):
    product = make_product(workspace)
    budget = set_limit(workspace, "100")
    ProductBudget.objects.create(budget=budget, product=product, monthly_limit=1)
    pay(workspace, "1", product)
    notes = Notification.objects.filter(recipient=owner, category="budget")
    assert notes.count() == 3 and {note.product_id for note in notes} == {product.pk}
    assert "LaunchKit" in notes[0].body


# The month

AUGUST = date(2026, 8, 1)


def at(value):
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


@pytest.mark.parametrize(
    "zone,month,start,end",
    [
        ("UTC", date(2026, 12, 1), "2026-12-01T00:00", "2027-01-01T00:00"),
        ("Asia/Tashkent", AUGUST, "2026-07-31T19:00", "2026-08-31T19:00"),
        # Summer time begins and ends inside these two.
        ("Europe/Berlin", date(2026, 3, 1), "2026-02-28T23:00", "2026-03-31T22:00"),
        ("Europe/Berlin", date(2026, 10, 1), "2026-09-30T22:00", "2026-10-31T23:00"),
    ],
)
def test_a_month_in_the_workspaces_time_zone(zone, month, start, end):
    period = periods.month_period(month, zone)
    assert (period.start, period.end) == (at(start), at(end))
    assert periods.current(None, zone, period.start).month == month
    before = periods.current(None, zone, period.start - timedelta(seconds=1))
    assert before.end == period.start


@pytest.mark.parametrize("new_zone", ["Pacific/Kiritimati", "Pacific/Pago_Pago", "Europe/Berlin"])
def test_changing_the_time_zone_resets_nothing(workspace, new_zone, monkeypatch):
    now = [at("2026-08-31T12:00")]
    monkeypatch.setattr(timezone, "now", lambda: now[0])
    set_limit(workspace, "1")
    pay(workspace, "1")
    workspace.default_timezone = new_zone
    workspace.save()
    for moment in ("2026-08-31T12:00", "2026-08-31T23:59"):
        now[0] = at(moment)
        with pytest.raises(BudgetExceeded):
            pay(workspace, "1")
    now[0] = at("2026-09-01T00:00")
    pay(workspace, "1")  # September, which began where August ended
    budget = Budget.objects.get()
    assert (budget.period_start, budget.month) == (at("2026-09-01T00:00"), date(2026, 9, 1))
    assert budget.period_end == periods.month_period(date(2026, 9, 1), new_zone).end
    for moment in ("2026-09-01T00:01", "2026-09-29T00:00"):
        now[0] = at(moment)
        with pytest.raises(BudgetExceeded):
            pay(workspace, "1")


def test_a_call_over_the_boundary_belongs_to_the_month_it_was_reserved_in(workspace, monkeypatch):
    now = [at("2026-08-31T23:59")]
    monkeypatch.setattr(timezone, "now", lambda: now[0])
    set_limit(workspace, "1")
    with services.metered(make_spend(workspace), estimate("1", 0), PRICES) as meter:
        now[0] = at("2026-09-01T00:05")
        meter.attempts = [("model-a", Usage(output=1000))]
    assert UsageRecord.objects.get().month == AUGUST
    pay(workspace, "1")  # September is untouched


# API


@pytest.fixture
def team(owner, workspace):
    """Two products, a member who sees only the first, and spending on both and on neither."""
    one, two = make_product(workspace), make_product(workspace, "Secret")
    set_limit(workspace, "100")
    ProductBudget.objects.create(budget=workspace.budget, product=two, monthly_limit=40)
    pay(workspace, "1", one, operation="chat")
    pay(workspace, "20", two)
    pay(workspace, "3", alias="fast-extract")
    member = add_member(workspace, "editor@example.com", "editor", products=[one]).user
    return {"owner": owner, "member": member, "one": one, "two": two, "workspace": workspace}


def get(user, workspace, path):
    return client_for(user).get(f"/api/v1/workspaces/{workspace.pk}/{path}")


def test_the_overview_of_the_workspace(team):
    body = get(team["owner"], team["workspace"], "usage").json()
    assert body["cost"] == "24.000000" and body["limit"] == "100.00"
    assert body["remaining"] == "76.000000" and body["scope"] == "workspace"
    assert body["tokens"]["output"] == 24_000
    assert [row["name"] for row in body["by_product"]] == ["Secret", None, "LaunchKit"]
    assert {row["operation"]: row["cost"] for row in body["by_operation"]} == {
        "content_generation": "23.000000",
        "chat": "1.000000",
    }
    assert "model-a" not in str(body)


@pytest.mark.parametrize("path", ["usage", "usage/products", "usage/records", "budget", "billing"])
def test_a_restricted_member_learns_nothing_about_other_products(team, path):
    response = get(team["member"], team["workspace"], path)
    assert response.status_code == 200
    text = response.content.decode()
    for hidden in ("Secret", str(team["two"].pk), "24.0", "23.0", "20.0", "100.00", "40.00"):
        assert hidden not in text, (hidden, text)


def test_a_restricted_members_own_numbers(team):
    body = get(team["member"], team["workspace"], "usage").json()
    assert (body["cost"], body["scope"], body["limit"], body["remaining"]) == (
        "1.000000",
        "products",
        None,
        None,
    )
    budget = get(team["member"], team["workspace"], "budget").json()
    assert budget["monthly_limit"] is None
    assert [row["name"] for row in budget["product_limits"]] == ["LaunchKit"]
    billing = get(team["member"], team["workspace"], "billing").json()
    assert billing["product_count"] == 1
    assert billing["ai_budget"] == {"currency": "USD", "limit": None, "spent": None}


def test_a_refusal_shows_amounts_only_to_those_who_see_everything(team, workspace):
    member = team["member"].memberships.get()
    set_limit(workspace, "1")
    with pytest.raises(BudgetExceeded) as raised:
        pay(workspace, "1", team["one"], viewer=member)
    assert "spent" not in raised.value.details
    with pytest.raises(BudgetExceeded) as raised:
        pay(workspace, "1", viewer=workspace.memberships.get(user=team["owner"]))
    assert raised.value.details["spent"] == "24.00"


def test_deleted_products_keep_their_own_row(team):
    products.delete_product(team["owner"], team["two"].pk, confirm_name="Secret", ip=None)
    body = get(team["owner"], team["workspace"], "usage").json()
    [row] = [row for row in body["by_product"] if row["deleted"]]
    assert (row["name"], row["product_id"], row["cost"]) == ("Secret", None, "20.000000")
    rows = get(team["owner"], team["workspace"], "usage/products").json()["results"]
    assert [row["name"] for row in rows] == ["LaunchKit", "Secret"]
    hidden = get(team["member"], team["workspace"], "usage").json()
    assert "Secret" not in str(hidden) and hidden["cost"] == "1.000000"


def test_products_with_their_caps(team):
    make_product(team["workspace"], "Unused")
    rows = get(team["owner"], team["workspace"], "usage/products").json()["results"]
    assert [(row["name"], row["cost"], row["monthly_limit"]) for row in rows] == [
        ("LaunchKit", "1.000000", None),
        ("Secret", "20.000000", "40.00"),
        ("Unused", "0.000000", None),
    ]


def test_records_and_their_filters(team):
    def records(query=""):
        body = get(team["owner"], team["workspace"], f"usage/records{query}").json()
        return [row["cost"] for row in body["results"]]

    assert records() == ["3.000000", "20.000000", "1.000000"]
    assert records("?operation=chat") == ["1.000000"]
    assert records("?model=fast-extract") == ["3.000000"]
    assert records(f"?product={team['two'].pk}") == ["20.000000"]
    later = (timezone.now() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert records(f"?from={later}") == []
    assert len(records(f"?to={later}")) == 3
    assert (
        get(team["member"], team["workspace"], f"usage/records?product={team['two'].pk}").json()[
            "results"
        ]
        == []
    )
    page = get(team["owner"], team["workspace"], "usage/records?page_size=2").json()
    assert len(page["results"]) == 2 and page["next"]
    row = page["results"][0]
    assert row["model"] == "fast-extract" and "model_id" not in row and row["run_id"] is None
    assert_error(
        get(team["owner"], team["workspace"], "usage/records?from=x"), 400, "validation_error"
    )


def test_a_past_month(team):
    body = get(team["owner"], team["workspace"], "usage?month=2025-01").json()
    assert (body["month"], body["cost"], body["limit"]) == ("2025-01", "0.000000", None)
    assert body["period_start"] == "2025-01-01T00:00:00Z"
    response = get(team["owner"], team["workspace"], "usage?month=2025-13")
    assert_error(response, 400, "validation_error")


def put(user, workspace, limit="100", caps=()):
    body = {"monthly_limit": limit, "product_limits": list(caps)}
    return client_for(user).put(f"/api/v1/workspaces/{workspace.pk}/budget", body, format="json")


@pytest.mark.parametrize("role", ["admin", "editor", "viewer"])
def test_only_the_owner_changes_the_budget(workspace, role):
    user = add_member(workspace, "x@example.com", role).user
    assert_error(put(user, workspace), 403, "permission_denied")


def test_setting_the_budget(team):
    owner, workspace, one, two = (team[k] for k in ("owner", "workspace", "one", "two"))
    response = put(owner, workspace, "75.50", [{"product_id": str(one.pk), "monthly_limit": "5"}])
    assert response.status_code == 200, response.content
    assert response.json()["monthly_limit"] == "75.50"
    assert {row["name"]: row["monthly_limit"] for row in response.json()["product_limits"]} == {
        "LaunchKit": "5.00",
        "Secret": None,  # caps are replaced as a whole
    }
    events = AuditEvent.objects.filter(action="budget.changed")
    changes = {(e.metadata["from"], e.metadata["to"]) for e in events}
    assert changes == {("100.00", "75.50"), (None, "5.00"), ("40.00", None)}
    assert events.filter(product_scoped=True).count() == 2
    put(owner, workspace, "75.50", [{"product_id": str(one.pk), "monthly_limit": "5.00"}])
    assert AuditEvent.objects.filter(action="budget.changed").count() == 3


@pytest.mark.parametrize(
    "limit,caps",
    [
        ("-1", []),
        ("x", []),
        ("2000000", []),
        ("1", [{"product_id": "00000000-0000-0000-0000-000000000000", "monthly_limit": "1"}]),
        ("1", "twice"),
    ],
)
def test_invalid_budgets(team, limit, caps):
    if caps == "twice":
        caps = [{"product_id": str(team["one"].pk), "monthly_limit": "1"}] * 2
    assert_error(put(team["owner"], team["workspace"], limit, caps), 400, "validation_error")
    assert Budget.objects.get().monthly_limit == 100


def test_a_foreign_product_cannot_be_capped(team):
    other = make_product(make_workspace(make_user("o@example.com"), "Other"))
    cap = {"product_id": str(other.pk), "monthly_limit": "1"}
    assert_error(put(team["owner"], team["workspace"], "1", [cap]), 400, "validation_error")
