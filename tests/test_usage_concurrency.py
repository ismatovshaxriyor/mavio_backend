"""The budget under real parallel transactions."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from decimal import Decimal
from threading import Barrier, BrokenBarrierError

import pytest
from django.db import connection

from apps.ai.types import Usage
from apps.notifications.models import Notification
from apps.usage import services
from apps.usage.errors import BudgetExceeded
from apps.usage.models import Budget, ProductBudget, UsageRecord, UsageReservation
from tests.helpers import make_product, make_user, make_workspace
from tests.usage_helpers import PRICES, estimate, make_spend, pay, set_limit

pytestmark = pytest.mark.django_db(transaction=True)


def race(calls):
    barrier = Barrier(len(calls))

    def run(call):
        try:
            barrier.wait(timeout=10)
            call()
            return "ok"
        except BudgetExceeded as error:
            return error.details["scope"]
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return sorted(pool.map(run, calls))


def reservations(spends):
    return race([lambda s=s: services.reserve(s, estimate("1"), PRICES["model-a"]) for s in spends])


def hold_after_check(monkeypatch, parties):
    """Stretch the gap between the check and the insert until every thread is in it. With the
    real lock only one can be there: it gives up waiting, and the broken barrier lets the rest
    through one by one."""
    inside = Barrier(parties)
    check = services._check

    def check_then_wait(*args):
        check(*args)
        with suppress(BrokenBarrierError):
            inside.wait(timeout=0.5)

    monkeypatch.setattr(services, "_check", check_then_wait)


@pytest.fixture
def workspace():
    workspace = make_workspace(make_user())
    set_limit(workspace, "5")
    # Stores the period, so that no write of it lines the threads up before the check.
    pay(workspace, "0")
    assert Budget.objects.get().period_end
    return workspace


def test_parallel_calls_never_exceed_the_limit(workspace, monkeypatch):
    hold_after_check(monkeypatch, 8)
    assert reservations([make_spend(workspace)] * 8) == ["ok"] * 5 + ["workspace"] * 3
    assert services.reserved(workspace.pk, UsageReservation.objects.first().month) == 5


def test_parallel_calls_never_exceed_a_product_cap(workspace, monkeypatch):
    product = make_product(workspace)
    ProductBudget.objects.create(budget=Budget.objects.get(), product=product, monthly_limit=2)
    hold_after_check(monkeypatch, 6)
    assert reservations([make_spend(workspace, product)] * 6) == ["ok"] * 2 + ["product"] * 4
    assert UsageReservation.objects.count() == 2


def test_product_and_workspace_limits_together(workspace):
    one, two = make_product(workspace), make_product(workspace, "Two")
    budget = Budget.objects.get()
    ProductBudget.objects.create(budget=budget, product=one, monthly_limit=2)
    results = reservations([make_spend(workspace, one)] * 6 + [make_spend(workspace, two)] * 6)
    held = UsageReservation.objects
    assert held.count() == 5 and results.count("ok") == 5
    assert held.filter(product=one).count() <= 2


def test_parallel_settlements_warn_once(workspace):
    set_limit(workspace, "8")

    def call():
        pay(workspace, "1")

    assert race([call] * 8) == ["ok"] * 8
    titles = sorted(Notification.objects.values_list("title", flat=True))
    assert titles == [f"AI budget: {n}% used" for n in (100, 80, 90)]
    assert sum(UsageRecord.objects.values_list("cost", flat=True)) == 8


def test_settling_and_sweeping_at_once_count_each_call(workspace):
    reservation = services.reserve(make_spend(workspace), estimate("1"), PRICES["model-a"])
    UsageReservation.objects.update(expires_at="2000-01-01T00:00:00Z")
    actual = [services.line("model-a", Usage(output=500), PRICES["model-a"], "recorded")]
    race([services.settle_expired, lambda: services.settle(reservation, actual)])
    # Without the zero-cost record of the fixture.
    costs = sorted(UsageRecord.objects.filter(cost__gt=0).values_list("cost", flat=True))
    assert costs in ([Decimal("0.5")], [Decimal("0.1"), Decimal("0.5")])
    assert not UsageReservation.objects.exists()


def test_a_crash_between_reserve_and_settle_keeps_the_money_held(workspace):
    services.reserve(make_spend(workspace), estimate("5"), PRICES["model-a"])
    assert race([lambda: pay(workspace, "1")]) == ["workspace"]
    UsageReservation.objects.update(expires_at="2000-01-01T00:00:00Z")
    assert services.settle_expired() == 1
    assert race([lambda: pay(workspace, "1")]) == ["ok"]
