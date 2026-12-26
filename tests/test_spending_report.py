"""The operator's report: sums, periods, who may see it, and the exports."""

import csv
import io
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from django.contrib.auth.models import Permission
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.ai.models import ProviderCredential
from apps.usage import admin, report
from apps.usage.models import PlatformRecord, ProviderStatement, UsageRecord
from tests.helpers import make_product, make_user, make_workspace

pytestmark = pytest.mark.django_db

PAGE = "/admin/usage/spendingreport/"
STATEMENTS = "/admin/usage/providerstatement/"
CREDENTIAL = "6f1c1f0a-0000-4000-8000-000000000001"


@pytest.fixture
def spending(db):
    """Three workspace records, one of them from before the new columns, and one check."""
    workspace = make_workspace(make_user(), "=HYPERLINK(1)")
    product = make_product(workspace, "+SUM(A1)")
    common = {
        "workspace": workspace,
        "operation": "chat",
        "alias": "fast-extract",
        "month": "2026-01-01",
    }
    known = {
        "adapter": "openai",
        "credential_id": CREDENTIAL,
        "credential_name": "@main",
        "job": "chat",
    }
    UsageRecord.objects.create(
        **common,
        **known,
        product=product,
        product_scoped=True,
        product_name=product.name,
        model_id="m-1",
        input_tokens=10,
        output_tokens=5,
        cost=Decimal("0.00000001"),
        status="recorded",
        duration_ms=100,
        fallback=False,
    )
    UsageRecord.objects.create(
        **common,
        **known,
        product_scoped=False,
        model_id="m-2",
        cost=Decimal("12345.67890123"),
        status="estimated",
        duration_ms=300,
        fallback=True,
    )
    UsageRecord.objects.create(
        **common, product_scoped=False, model_id="m-1", cost=Decimal("0.3"), status="recorded"
    )
    PlatformRecord.objects.create(
        adapter="openai",
        credential_id=CREDENTIAL,
        credential_name="@main",
        model_id="m-1",
        cost=Decimal("0.00000002"),
        status="recorded",
    )
    return workspace


TOTAL = Decimal("12345.97890126")


@pytest.mark.parametrize("group", report.GROUPS)
def test_the_total_is_the_rows_and_the_platform_line(spending, group):
    found = report.build(report.period_of("today"), group)

    assert found["total"]["cost"] == TOTAL
    assert sum(row["cost"] for row in found["rows"]) + found["platform"]["cost"] == TOTAL
    total = found["total"]
    assert (total["calls"], total["input_tokens"], total["output_tokens"]) == (4, 10, 5)
    assert (total["fallbacks"], total["inexact_share"], total["average_ms"]) == (1, 25.0, 200)
    assert found["platform"]["calls"] == 1


def test_what_the_rows_are_called(spending):
    def labels(group):
        return sorted(
            row["label"] for row in report.build(report.period_of("today"), group)["rows"]
        )

    assert labels("credential") == ["openai: @main", "unknown provider: unknown credential"]
    assert labels("job") == ["chat", "unknown"]
    assert labels("product") == ["=HYPERLINK(1) / (no product)", "=HYPERLINK(1) / +SUM(A1)"]
    assert len(labels("model")) == 3


@pytest.mark.parametrize(
    "asked, first, after",
    [
        ({"period": "today"}, (3, 10), (3, 11)),
        ({"period": "7d"}, (3, 4), (3, 11)),
        ({"period": "this_month"}, (3, 1), (3, 11)),
        ({"period": "month", "month": "2025-12"}, (2025, 12, 1), (2026, 1, 1)),
        ({"period": "range", "start": "2026-02-27", "end": "2026-03-01"}, (2, 27), (3, 2)),
    ],
)
def test_periods_are_whole_utc_days(monkeypatch, asked, first, after):
    monkeypatch.setattr(timezone, "now", lambda: datetime(2026, 3, 10, 23, 59, tzinfo=UTC))

    window = report.period_of(**asked)

    def day(value):
        return datetime(*((2026, *value) if len(value) == 2 else value), tzinfo=UTC)

    assert (window.start, window.end) == (day(first), day(after))


def test_a_record_outside_the_period_is_not_counted(spending):
    window = report.period_of("range", start="2020-01-01", end="2020-01-02")

    assert report.build(window, "day")["total"]["cost"] == 0


def operator(client, *, superuser=False, granted=False):
    user = make_user(f"staff{superuser}{granted}@example.com")
    user.is_staff, user.is_superuser = True, superuser
    user.save()
    if granted:
        user.user_permissions.add(Permission.objects.get(codename="view_spending"))
    client.force_login(user)
    return user


PAGES = [PAGE, PAGE + "grouped.csv", PAGE + "records.csv", STATEMENTS, STATEMENTS + "add/"]


@pytest.mark.parametrize("page", PAGES)
def test_only_those_allowed_see_spending(client, spending, page):
    operator(client)
    assert client.get(page).status_code == 403
    client.logout()
    assert client.get(page).status_code == 302


@pytest.mark.parametrize("who", [{"superuser": True}, {"granted": True}])
def test_the_report_shows_the_figures(client, spending, who):
    operator(client, **who)

    for group in report.GROUPS:
        body = client.get(PAGE, {"period": "today", "group": group}).content.decode()
        assert str(TOTAL) in body and "Platform (credential checks)" in body
    assert client.get(PAGE, {"period": "month", "month": "nonsense"}).status_code == 200
    assert client.get(PAGE + "records.csv", {"period": "range"}).status_code == 400
    assert "AI spending report" in client.get("/admin/").content.decode()


def rows(response):
    return list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))


def test_the_exports_are_safe_in_a_spreadsheet(client, spending):
    operator(client, superuser=True)

    grouped = rows(client.get(PAGE + "grouped.csv", {"period": "today", "group": "workspace"}))
    raw = rows(client.get(PAGE + "records.csv", {"period": "today"}))

    assert grouped[1][0] == "'=HYPERLINK(1)" and grouped[-1][0] == "Total"
    assert grouped[-1][grouped[0].index("cost")] == str(TOTAL)
    named = [dict(zip(raw[0], row, strict=True)) for row in raw[1:]]
    assert [row["kind"] for row in named] == ["workspace"] * 3 + ["platform"]
    assert sum(Decimal(row["cost"]) for row in named) == TOTAL
    assert named[0]["product_name"] == "'+SUM(A1)" and named[0]["credential_name"] == "'@main"
    assert named[0]["workspace__name"] == "'=HYPERLINK(1)"


def test_too_many_records_are_refused_not_cut(client, spending, monkeypatch):
    operator(client, superuser=True)
    monkeypatch.setattr(admin, "MAX_EXPORT_ROWS", 3)

    response = client.get(PAGE + "records.csv", {"period": "today"})

    assert response.status_code == 400 and "4 records" in response.content.decode()


@pytest.mark.parametrize("group", report.GROUPS)
def test_the_queries_do_not_grow_with_the_rows(spending, group):
    with CaptureQueriesContext(connection) as queries:
        report.build(report.period_of("today"), group)

    assert len(queries) == 2


def test_what_a_provider_charged_is_set_against_what_was_recorded(client, spending):
    operator(client, superuser=True)
    credential = ProviderCredential.objects.create(
        pk=CREDENTIAL, adapter="openai", name="main", encrypted_key="x"
    )
    today = timezone.now().date()
    entry = {"credential": credential.pk, "month": today.isoformat(), "charged": "13000"}

    assert client.post(STATEMENTS + "add/", entry).status_code == 302
    again = client.post(STATEMENTS + "add/", entry)

    assert "entered already" in again.content.decode()
    statement = ProviderStatement.objects.get()
    assert (statement.month, statement.credential_name) == (today.replace(day=1), "main")
    body = client.get(STATEMENTS).content.decode()
    # The two records with this credential and the check; the old record names none.
    assert "12345.67890126" in body and "654.32109874" in body
    credential.delete()
    assert client.get(f"{STATEMENTS}{statement.pk}/change/").status_code == 200


@pytest.mark.parametrize(
    "asked",
    [
        "period=range&start=2026-01-01&end=9999-12-31",
        "period=month&month=9999-12",
        "period=range&start=2026-02-02&end=2026-02-01",
        "period=month&month=winter",
    ],
)
def test_a_period_that_cannot_be_shown_is_said_not_a_crash(client, spending, asked):
    operator(client, superuser=True)
    assert b"cannot be read" in client.get(f"{PAGE}?{asked}").content
    assert client.get(f"{PAGE}grouped.csv?{asked}").status_code == 400


def test_a_statement_for_a_month_to_come_is_refused(client, db):
    from apps.ai.models import ProviderCredential
    from apps.usage.models import ProviderStatement

    credential = ProviderCredential.objects.create(adapter="openai", name="Main")
    operator(client, superuser=True)
    data = {"credential": str(credential.pk), "month": "9999-12-01", "charged": "1", "note": ""}
    assert b"has not begun" in client.post(f"{STATEMENTS}add/", data).content
    assert not ProviderStatement.objects.exists()
