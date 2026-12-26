"""The weekly report: one finished week, computed by code and kept as it was.

It is made on request and, once the week has ended in the product's time zone, by the tick. No AI
is involved, so a paused agent and a spent budget change nothing: pausing stops work, not the
record of it. An archived product gets none from the tick. After downtime the tick makes the
weeks it missed, up to `CATCH_UP` back.
"""

import logging
from datetime import date, timedelta

from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.agent.models import AgentState, Weekday
from apps.core.errors import APIError
from apps.notifications.models import Category
from apps.notifications.services import notify
from apps.products.locking import lock_product, product_write
from apps.products.models import Product, ProductStatus
from apps.reports import ai, figures, goals
from apps.reports.definitions import METRICS
from apps.reports.models import Goal, WeeklyReport
from apps.reports.periods import period
from apps.strategy.models import PlanStatus, WeeklyPlan
from apps.tasks import times

logger = logging.getLogger(__name__)

CATCH_UP = 4  # weeks
PER_TICK = 50
TICK_NAME = "Mavio"
MAX_VERSIONS = 50


def last_finished_week(product) -> date:
    return times.monday(times.today(product)) - timedelta(days=7)


def _born(product) -> date:
    return figures.local_day(product, product.created_at)


def _due(product, week: date, preferences) -> bool:
    """Whether the report of a finished week is due: on the product's report day and time of
    the week after it."""
    day = week + timedelta(days=7 + Weekday.values.index(preferences.report_day))
    return timezone.now() >= times.to_utc(product, day, preferences.report_time)


def _partial(data) -> list:
    """What of the numbers is not wholly known, by metric and reason."""
    return [
        {"key": row["key"], "reason": row["current"]["reason"]}
        for row in data["overview"]["metrics"]
        if row["current"]["reason"] and row["current"]["reason"] != "not_supported"
    ]


def snapshot(product, week: date) -> dict:
    span = period(product, week, week + timedelta(days=6))
    found = list(Goal.objects.filter(product=product).order_by("-is_primary", "created_at"))
    # As they stood on the last day of the week.
    reached = goals.progress(product, found, today=span.last)
    plan = (
        WeeklyPlan.objects.filter(
            product=product,
            week_start=week,
            status__in=(PlanStatus.ACTIVE, PlanStatus.PAUSED),
        )
        .order_by("-number")
        .first()
    )
    return {
        "week_start": week.isoformat(),
        "week_end": span.last.isoformat(),
        "time_zone": product.timezone,
        "plan": {"id": str(plan.pk), "week_number": plan.week_number} if plan else None,
        "overview": figures.overview(product, span, compared=True),
        "content": figures.content(product, span),
        "execution": figures.execution(product, span),
        "goals": [
            {
                "id": str(goal.pk),
                "objective": goal.objective_text or goal.get_objective_display(),
                "kpi": goal.kpi,
                "kpi_label": goal.kpi_label,
                "target": goal.target,
                "cadence": goal.cadence,
                **reached[goal.pk],
            }
            for goal in found
        ],
        "definitions": list(METRICS),
    }


def _store(product, week: date, name: str) -> WeeklyReport:
    """The next version. Call under the product lock."""
    last = WeeklyReport.objects.filter(product=product, week_start=week)
    version = (last.aggregate(last=Max("version"))["last"] or 0) + 1
    if version > MAX_VERSIONS:
        raise APIError(
            "report_limit_reached",
            "This week has too many versions.",
            status.HTTP_409_CONFLICT,
        )
    data = snapshot(product, week)
    return WeeklyReport.objects.create(
        product=product,
        week_start=week,
        version=version,
        data=data,
        partial=_partial(data),
        created_by_name=name,
    )


def create(user, product_id, *, week_start: date | None = None) -> WeeklyReport:
    with product_write(user, product_id, "content.edit") as product:
        week = week_start or last_finished_week(product)
        if week.weekday() != 0:
            raise ValidationError({"week_start": ["A week starts on a Monday."]})
        if week > last_finished_week(product):
            raise ValidationError({"week_start": ["This week has not ended."]})
        if week + timedelta(days=6) < _born(product):
            raise ValidationError({"week_start": ["The product did not exist yet."]})
        return _store(product, week, user.full_name)


def _missing(products) -> list[tuple]:
    """(product, week) with no report: the finished weeks of the catch-up span, oldest first."""
    wanted = []
    states = {s.product_id: s for s in AgentState.objects.filter(product__in=products)}
    for product in products:
        last = last_finished_week(product)
        born = _born(product)
        weeks = (last - timedelta(weeks=n) for n in range(CATCH_UP - 1, -1, -1))
        preferences = states.get(product.pk) or AgentState(product=product)
        wanted += [
            (product, week)
            for week in weeks
            if week + timedelta(days=6) >= born
            and (week != last or _due(product, week, preferences))
        ]
    if not wanted:
        return []
    have = set(
        WeeklyReport.objects.filter(week_start__gte=min(week for _, week in wanted)).values_list(
            "product_id", "week_start"
        )
    )
    return [(product, week) for product, week in wanted if (product.pk, week) not in have]


def _make_due(product_id, week: date) -> None:
    with transaction.atomic():
        lock_product(product_id)  # refuses an archived one
        product = Product.objects.select_related("workspace").get(pk=product_id)
        # Another worker may have made it while this one waited for the lock.
        if WeeklyReport.objects.filter(product=product, week_start=week).exists():
            return
        report = _store(product, week, TICK_NAME)
        # Only of the newest week: catching up spends nothing on the old ones.
        if week == last_finished_week(product):
            ai.offer(product, report)
        # One notice, of the newest week only: catching up does not flood.
        if week == last_finished_week(product):
            notify(
                product.workspace,
                Category.REPORT,
                "The weekly report is ready",
                f"{product.name}, week of {week.isoformat()}.",
                product=product,
                target_type="weekly_report",
                target_id=str(report.pk),
                dedupe_key=f"weekly-report-{product.pk}-{week}",
            )


def make_due() -> int:
    """Make what is missing; one product's failure does not hold the others."""
    products = list(Product.objects.filter(status=ProductStatus.ACTIVE).order_by("pk"))
    made = 0
    for product, week in _missing(products):
        if made >= PER_TICK:  # the rest at the next tick
            break
        try:
            _make_due(product.pk, week)
            made += 1
        except Exception as error:  # the next tick tries again
            logger.error("Weekly report of %s failed: %s", product.pk, type(error).__name__)
    return made
