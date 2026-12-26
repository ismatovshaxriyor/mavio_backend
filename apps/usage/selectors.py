"""Read queries. A member without all products sees their products' numbers only, so nothing
about other products can be worked out from a total."""

from datetime import date
from decimal import Decimal

from django.db.models import Count, Sum
from django.utils import timezone

from apps.usage import periods, services
from apps.usage.models import Budget, ProductBudget, UsageRecord, UsageReservation
from apps.workspaces.access import accessible_products

ZERO = Decimal(0)
TOKENS = {
    "input": Sum("input_tokens", default=0),
    "cache_read": Sum("cache_read_tokens", default=0),
    "cache_write": Sum("cache_write_tokens", default=0),
    "output": Sum("output_tokens", default=0),
    "image": Sum("image_tokens", default=0),
}


def visible(queryset, membership):
    queryset = queryset.filter(workspace_id=membership.workspace_id)
    if not membership.all_products:
        queryset = queryset.filter(product__in=accessible_products(membership))
    return queryset


def budget_of(workspace) -> Budget:
    """The stored budget, or the default one for a workspace that has none yet."""
    budget = Budget.objects.filter(workspace=workspace).first()
    return budget or Budget(workspace=workspace, monthly_limit=services.default_limit())


def current_period(workspace) -> periods.Period:
    return periods.current(budget_of(workspace), workspace.default_timezone, timezone.now())


def _period_of(workspace, month: date | None) -> tuple[periods.Period, bool]:
    current = current_period(workspace)
    if month is None or month == current.month:
        return current, True
    return periods.month_period(month, workspace.default_timezone), False


def _records(membership, month):
    return visible(UsageRecord.objects.filter(month=month), membership)


def _by_product(records) -> list[dict]:
    """One row per product; spending outside products and of deleted ones keeps its own row."""
    rows = records.values("product_id", "product__name", "product_scoped", "product_name")
    merged = {}
    for row in rows.annotate(cost=Sum("cost"), **TOKENS).order_by():
        deleted = row["product_scoped"] and row["product_id"] is None
        key = (row["product_id"], row["product_name"] if deleted else None)
        entry = merged.setdefault(
            key,
            {
                "product_id": row["product_id"],
                "name": row["product__name"] or key[1],
                "deleted": deleted,
                "cost": ZERO,
                "tokens": dict.fromkeys(TOKENS, 0),
            },
        )
        entry["cost"] += row["cost"]
        for name in TOKENS:
            entry["tokens"][name] += row[name]
    return sorted(merged.values(), key=lambda entry: (-entry["cost"], entry["name"] or ""))


def overview(membership, month=None) -> dict:
    workspace = membership.workspace
    period, is_current = _period_of(workspace, month)
    records = _records(membership, period.month)
    totals = records.aggregate(cost=Sum("cost", default=ZERO), **TOKENS)
    cost = totals.pop("cost")
    limit = remaining = None
    held = ZERO
    if is_current:
        held = visible(UsageReservation.objects.filter(month=period.month), membership)
        held = held.aggregate(total=Sum("amount", default=ZERO))["total"]
        if membership.all_products:
            limit = budget_of(workspace).monthly_limit
            remaining = max(limit - cost - held, ZERO)
    operations = records.values("operation").annotate(cost=Sum("cost"), calls=Count("id"))
    return {
        "month": f"{period.month:%Y-%m}",
        "period_start": period.start,
        "period_end": period.end,
        "scope": "workspace" if membership.all_products else "products",
        "currency": "USD",
        "cost": cost,
        "reserved": held,
        "limit": limit,
        "remaining": remaining,
        "tokens": totals,
        "by_product": _by_product(records),
        "by_operation": list(operations.order_by("-cost", "operation")),
    }


def products(membership, month=None) -> dict:
    """Every product the member may see, also the unused ones, with its cap."""
    period, is_current = _period_of(membership.workspace, month)
    rows = _by_product(_records(membership, period.month))
    used = {row["product_id"]: row for row in rows if row["product_id"] is not None}
    caps = dict(
        ProductBudget.objects.filter(budget__workspace_id=membership.workspace_id).values_list(
            "product_id", "monthly_limit"
        )
    )
    results = []
    for product in accessible_products(membership).order_by("name", "pk"):
        row = used.get(product.pk) or {
            "product_id": product.pk,
            "name": product.name,
            "deleted": False,
            "cost": ZERO,
            "tokens": dict.fromkeys(TOKENS, 0),
        }
        cap = caps.get(product.pk) if is_current else None
        results.append({**row, "monthly_limit": cap})
    results += [{**row, "monthly_limit": None} for row in rows if row["deleted"]]
    return {"month": f"{period.month:%Y-%m}", "currency": "USD", "results": results}


def records(membership, *, product=None, operation=None, model=None, start=None, end=None):
    filters = {
        "product_id": product,
        "operation": operation,
        "alias": model,
        "created_at__gte": start,
        "created_at__lte": end,
    }
    return visible(UsageRecord.objects.all(), membership).filter(
        **{name: value for name, value in filters.items() if value is not None}
    )


def budget(membership) -> dict:
    workspace = membership.workspace
    current = budget_of(workspace)
    period = current_period(workspace)
    caps = dict(
        ProductBudget.objects.filter(budget__workspace=workspace).values_list(
            "product_id", "monthly_limit"
        )
    )
    return {
        "currency": "USD",
        "monthly_limit": current.monthly_limit if membership.all_products else None,
        "product_limits": [
            {"product_id": p.pk, "name": p.name, "monthly_limit": caps.get(p.pk)}
            for p in accessible_products(membership).order_by("name", "pk")
        ],
        "warning_thresholds": list(services.THRESHOLDS),
        "period_end": period.end,
    }


def billing(membership) -> dict:
    workspace = membership.workspace
    period = current_period(workspace)
    limit = spent = None
    if membership.all_products:
        limit = budget_of(workspace).monthly_limit
        spent = services.spent(workspace.pk, period.month)
    return {
        "plan": {"code": "early_access_pilot", "name": "Early Access Pilot", "status": "active"},
        "period_start": period.start,
        "period_end": period.end,
        "product_count": accessible_products(membership).count(),
        "ai_budget": {"currency": "USD", "limit": limit, "spent": spent},
        "invoices": [],
    }
