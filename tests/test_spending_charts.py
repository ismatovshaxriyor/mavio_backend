from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.usage import charts, report
from apps.usage.models import PlatformRecord, UsageRecord
from tests.helpers import make_user, make_workspace

pytestmark = pytest.mark.django_db
PAGE = "/admin/usage/spendingreport/"
NOW = datetime(2026, 3, 10, 12, tzinfo=UTC)


@pytest.fixture
def spend(db, monkeypatch):
    workspace = make_workspace(make_user(), "<img src=x onerror=alert(1)>")

    def add(cost, when=NOW, *, platform=False, **values):
        # `created_at` is set on insert and the rows cannot be changed afterwards.
        with monkeypatch.context() as patched:
            patched.setattr(timezone, "now", lambda: when)
            if platform:
                return PlatformRecord.objects.create(
                    model_id="check", cost=Decimal(cost), status="recorded"
                )
            values = {"model_id": "m-1", "job": "writing", **values}
            return UsageRecord.objects.create(
                workspace=workspace,
                operation="chat",
                alias="fast-extract",
                month=when.date().replace(day=1),
                product_scoped=False,
                cost=Decimal(cost),
                status="recorded",
                **values,
            )

    monkeypatch.setattr(timezone, "now", lambda: NOW)
    return add


def drawn(window, group="credential"):
    return charts.build(window, report.build(window, group), group)


@pytest.mark.parametrize("group", report.GROUPS)
def test_every_chart_comes_to_the_total(spend, group):
    for number in range(12):
        spend(f"0.{number + 1:03}", model_id=f"m-{number}", job=("chat", "plan", "")[number % 3])
    spend("0.5", datetime(2026, 3, 2, 23, 59, tzinfo=UTC), platform=True)
    window = report.period_of("this_month")
    total = report.build(window, group)["total"]

    found = drawn(window, group)

    assert sum(column["cost"] for column in found["time"]["columns"]) == total["cost"]
    assert sum(column["calls"] for column in found["time"]["columns"]) == total["calls"] == 13
    for chart in found["ranked"]:
        assert sum(bar["cost"] for bar in chart["bars"]) == total["cost"]
        assert len(chart["bars"]) <= charts.MOST_BARS


def test_days_without_spending_are_there_and_days_to_come_are_not(spend):
    spend("0.02", datetime(2026, 3, 2, 23, 59, tzinfo=UTC))
    spend("0.03", datetime(2026, 3, 3, 0, 0, tzinfo=UTC))

    columns = drawn(report.period_of("this_month"))["time"]["columns"]

    assert [column["start"].day for column in columns] == list(range(1, 11))
    assert [column["cost"] for column in columns[:4]] == [0, Decimal("0.02"), Decimal("0.03"), 0]


@pytest.mark.parametrize(
    "start, end, earliest, unit, count",
    [
        ("2026-01-05", "2026-03-07", date(2026, 1, 5), "day", 62),
        ("2025-11-01", "2026-03-10", date(2025, 11, 20), "month", 5),
        ("0001-01-01", "9999-12-30", date(2012, 6, 1), "year", 15),
    ],
)
def test_long_periods_are_drawn_in_larger_steps(spend, start, end, earliest, unit, count):
    spend("1", datetime(earliest.year, earliest.month, earliest.day, tzinfo=UTC))
    spend("2", datetime(2026, 3, 7, tzinfo=UTC))

    time = drawn(report.period_of("range", start=start, end=end))["time"]

    assert (time["unit"], len(time["columns"])) == (unit, count)
    assert sum(column["cost"] for column in time["columns"]) == 3


@pytest.mark.parametrize(
    "value, text",
    [("0", "$0"), ("0.00000002", "<$0.0001"), ("0.00125", "$0.0012"), ("1234.5", "$1,234.50")],
)
def test_money_is_short_but_never_nothing(value, text):
    assert charts.dollars(Decimal(value)) == text


def test_the_page_draws_and_escapes(client, spend):
    admin = make_user("chief@example.com")
    admin.is_staff = admin.is_superuser = True
    admin.save()
    client.force_login(admin)
    empty = client.get(PAGE, {"period": "month", "month": "2020-01"}).content.decode()
    spend("0.25")
    full = client.get(PAGE).content.decode()

    assert "Nothing was spent" in empty and "spending-column" not in empty
    assert "By kind of work" in full and "$0.25" in full
    assert "<img src=x" not in full
