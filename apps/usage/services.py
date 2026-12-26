"""Every paid call goes through `metered`: it reserves, lets the caller call, and settles.

The budget row is locked only inside short transactions, never while a provider is being called;
`durable=True` makes a caller that holds a transaction open fail at once. Nothing here can raise
a limit: only `set_budget`, behind `budget.manage`, changes one.
"""

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.ai.errors import AIError
from apps.ai.pricing import Price
from apps.ai.types import Usage
from apps.audit.models import Action
from apps.audit.services import record
from apps.notifications.models import Category
from apps.notifications.services import notify
from apps.products.models import Product
from apps.usage import periods
from apps.usage.errors import BudgetExceeded
from apps.usage.models import (
    Budget,
    ProductBudget,
    UsageRecord,
    UsageReservation,
    UsageStatus,
)
from apps.workspaces.access import get_workspace_or_404, require
from apps.workspaces.models import Workspace

THRESHOLDS = (80, 90, 100)
ZERO = Decimal(0)


@dataclass(frozen=True)
class Spend:
    """Who spends, and on what."""

    workspace: Workspace
    operation: str
    alias: str
    model_id: str
    product: Product | None = None
    run_ref: str = ""
    # The member who asked, if any: decides what a refusal may tell them.
    viewer: object = None


@dataclass(frozen=True)
class Estimate:
    highest_cost: Decimal  # reserved
    input_tokens: int  # recorded, with any output seen, when the outcome stays unknown


@dataclass
class Meter:
    # (provider model id, usage) as the provider reported them.
    attempts: list = field(default_factory=list)
    output_characters: int = 0


def default_limit() -> Decimal:
    return settings.AI_DEFAULT_MONTHLY_BUDGET_USD


def create_budget(workspace) -> Budget:
    return Budget.objects.get_or_create(
        workspace=workspace, defaults={"monthly_limit": default_limit()}
    )[0]


def _locked_budget(workspace_id) -> Budget:
    """Call inside a transaction."""
    create_budget(Workspace(pk=workspace_id))
    return (
        Budget.objects.select_for_update(of=("self",), no_key=True)
        .select_related("workspace")
        .get(workspace_id=workspace_id)
    )


def _period(budget, now) -> periods.Period:
    """The running period, stored as soon as something depends on it."""
    period = periods.current(budget, budget.workspace.default_timezone, now)
    if period.end != budget.period_end:
        budget.period_start, budget.period_end, budget.month = (
            period.start,
            period.end,
            period.month,
        )
        budget.save(update_fields=["period_start", "period_end", "month", "updated_at"])
    return period


def spent(workspace_id, month, **filters) -> Decimal:
    records = UsageRecord.objects.filter(workspace_id=workspace_id, month=month, **filters)
    return records.aggregate(total=Sum("cost"))["total"] or ZERO


def reserved(workspace_id, month, **filters) -> Decimal:
    held = UsageReservation.objects.filter(workspace_id=workspace_id, month=month, **filters)
    return held.aggregate(total=Sum("amount"))["total"] or ZERO


def _check(budget, period, spend: Spend, amount: Decimal) -> None:
    workspace_id = budget.workspace_id
    scopes = [("workspace", budget.monthly_limit, {})]
    if spend.product is not None:
        cap = ProductBudget.objects.filter(budget=budget, product=spend.product).first()
        if cap is not None:
            scopes.append(("product", cap.monthly_limit, {"product_id": spend.product.pk}))
    for scope, limit, filters in scopes:
        already = spent(workspace_id, period.month, **filters)
        used = already + reserved(workspace_id, period.month, **filters)
        if used < limit and used + amount <= limit:
            continue
        # The workspace's numbers cover products a restricted member may not know about.
        visible = scope == "product" or (spend.viewer is not None and spend.viewer.all_products)
        raise BudgetExceeded(
            scope,
            resets_at=period.end,
            limit=limit if visible else None,
            spent=already if visible else None,
            product_id=filters.get("product_id"),
        )


def ensure_available(product) -> None:
    """Raise BudgetExceeded if nothing is left to spend for `product`. It reserves nothing: every
    call is still checked when it is made."""
    spend = Spend(product.workspace, "", "", "", product=product)
    with transaction.atomic():
        budget = _locked_budget(product.workspace_id)
        _check(budget, _period(budget, timezone.now()), spend, ZERO)


def reserve(spend: Spend, estimate: Estimate, price: Price) -> UsageReservation:
    if spend.product is not None and spend.product.workspace_id != spend.workspace.pk:
        raise ValueError("The product belongs to another workspace.")
    input_cost = price.cost(Usage(input=estimate.input_tokens))
    with transaction.atomic(durable=True):
        budget = _locked_budget(spend.workspace.pk)
        now = timezone.now()
        period = _period(budget, now)
        _check(budget, period, spend, estimate.highest_cost)
        return UsageReservation.objects.create(
            workspace_id=budget.workspace_id,
            product=spend.product,
            product_scoped=spend.product is not None,
            product_name=spend.product.name if spend.product else "",
            operation=spend.operation,
            alias=spend.alias,
            model_id=spend.model_id,
            run_ref=spend.run_ref,
            month=period.month,
            amount=estimate.highest_cost,
            input_tokens=estimate.input_tokens,
            estimated_cost=input_cost,
            expires_at=now + timedelta(seconds=settings.AI_RESERVATION_SECONDS),
        )


def _record(reservation, product, model_id, usage: Usage, cost: Decimal, status) -> None:
    UsageRecord.objects.create(
        workspace_id=reservation.workspace_id,
        product=product,
        product_scoped=reservation.product_scoped,
        product_name=reservation.product_name,
        operation=reservation.operation,
        alias=reservation.alias,
        model_id=model_id,
        run_ref=reservation.run_ref,
        month=reservation.month,
        input_tokens=usage.input,
        cache_read_tokens=usage.cache_read,
        cache_write_tokens=usage.cache_write,
        output_tokens=usage.output,
        cost=cost,
        status=status,
    )


def _locked_product(reservation) -> Product | None:
    """Locked, so that it cannot be deleted before the records that name it are written."""
    if reservation.product_id is None:
        return None
    products = Product.objects.select_for_update(no_key=True)
    return products.filter(pk=reservation.product_id).first()


def settle(reservation: UsageReservation, records: list) -> None:
    """Replace the reservation with `records`: (model id, usage, cost, status)."""
    with transaction.atomic(durable=True):
        budget = _locked_budget(reservation.workspace_id)
        product = _locked_product(reservation)
        # Already gone if the sweeper took it for dead; what the provider reports still counts.
        UsageReservation.objects.filter(pk=reservation.pk).delete()
        for model_id, usage, cost, status in records:
            _record(reservation, product, model_id, usage, cost, status)
        if records:
            _announce(budget, reservation.month, product)


@contextmanager
def metered(spend: Spend, estimate: Estimate, prices: dict[str, Price]):
    """`prices` holds the price of the model asked and of its refusal fallback, if any.

    The caller fills the yielded `Meter`. However the block ends, the reservation is settled:
    with the provider's counts, with an estimate when the outcome is unknown, or with nothing
    when the request is certainly not billed.
    """
    reservation = reserve(spend, estimate, prices[spend.model_id])
    meter = Meter()
    try:
        yield meter
    except AIError as error:
        if error.attempts and error.interrupted:
            settle(reservation, _cut_off(reservation, error, meter, prices))
        elif error.attempts:
            settle(reservation, _priced(error.attempts, prices, UsageStatus.PARTIAL))
        elif error.billed is False and not meter.output_characters:
            settle(reservation, [])
        else:
            settle(reservation, _estimated(reservation, meter, prices))
        raise
    except BaseException:
        # Also a consumer that stops reading a stream (GeneratorExit).
        settle(reservation, _estimated(reservation, meter, prices))
        raise
    if meter.attempts:
        settle(reservation, _priced(meter.attempts, prices, UsageStatus.RECORDED))
    else:
        settle(reservation, _estimated(reservation, meter, prices))


def _priced(attempts, prices, status) -> list:
    records = []
    for model_id, usage in attempts:
        # A model we did not expect is charged at the dearest price we were prepared for.
        cost = (
            prices[model_id].cost(usage)
            if model_id in prices
            else max(price.cost(usage) for price in prices.values())
        )
        records.append((model_id, usage, cost, status))
    return records


def _cut_off(reservation, error, meter, prices) -> list:
    """An answer that broke off: the input the provider had reported, and at least the output
    that was seen. The final count is unknown, so it is an estimate, within the reservation."""
    *earlier, (model_id, usage) = error.attempts
    seen = max(meter.output_characters, error.seen_characters) // 3
    usage = replace(usage, output=max(usage.output, seen))
    records = _priced([*earlier, (model_id, usage)], prices, UsageStatus.ESTIMATED)
    left = reservation.amount
    capped = []
    for model_id, usage, cost, status in records:
        cost = min(cost, left)
        left -= cost
        capped.append((model_id, usage, cost, status))
    return capped


def _estimated(reservation, meter, prices) -> list:
    usage = Usage(input=reservation.input_tokens, output=meter.output_characters // 3)
    cost = min(prices[reservation.model_id].cost(usage), reservation.amount)
    return [(reservation.model_id, usage, cost, UsageStatus.ESTIMATED)]


def settle_expired() -> int:
    """Reservations whose process died: the call may well have been billed."""
    count = 0
    for reservation in UsageReservation.objects.filter(expires_at__lte=timezone.now()):
        with transaction.atomic():
            budget = _locked_budget(reservation.workspace_id)
            product = _locked_product(reservation)
            current = UsageReservation.objects.select_for_update().filter(pk=reservation.pk).first()
            if current is None:
                continue
            usage = Usage(input=current.input_tokens)
            cost, status = current.estimated_cost, UsageStatus.ESTIMATED
            _record(current, product, current.model_id, usage, cost, status)
            current.delete()
            _announce(budget, current.month, product)
            count += 1
    return count


def _announce(budget, month, product) -> None:
    """Tell those who may manage the budget, once per month, scope, threshold and limit.

    A raised limit is a new fact, so crossing a threshold of it is announced again.
    """
    scopes = [(None, budget.monthly_limit, "The workspace", {})]
    if product is not None:
        cap = ProductBudget.objects.filter(budget=budget, product=product).first()
        if cap is not None:
            scopes.append((product, cap.monthly_limit, product.name, {"product_id": product.pk}))
    for scoped_product, limit, label, filters in scopes:
        if limit <= 0:
            continue
        total = spent(budget.workspace_id, month, **filters)
        for threshold in THRESHOLDS:
            if total * 100 < limit * threshold:
                continue
            notify(
                budget.workspace,
                Category.BUDGET,
                f"AI budget: {threshold}% used",
                f"{label} has used at least {threshold}% of its ${limit:.2f} AI budget "
                f"for {month:%B %Y}.",
                permission="budget.manage",
                product=scoped_product,
                target_type="budget",
                target_id=budget.pk,
                dedupe_key=(
                    f"budget:{budget.pk}:{scoped_product.pk if scoped_product else 'workspace'}:"
                    f"{month:%Y-%m}:{threshold}:{limit:.2f}"
                ),
            )


def announce_refusal(workspace, product, scope: str) -> None:
    """Work was stopped by the budget, which can happen before the 100% warning. Told to those
    who may manage it, once per month and scope. Call inside a transaction."""
    budget = create_budget(workspace)
    month = periods.current(budget, workspace.default_timezone, timezone.now()).month
    scoped = product if scope == "product" else None
    notify(
        workspace,
        Category.BUDGET,
        "AI work stopped by the budget",
        f"{scoped.name if scoped else 'The workspace'} has too little of its AI budget for "
        f"{month:%B %Y} left for the next request.",
        permission="budget.manage",
        product=scoped,
        target_type="budget",
        target_id=budget.pk,
        dedupe_key=(
            f"budget:{budget.pk}:{scoped.pk if scoped else 'workspace'}:{month:%Y-%m}:refused"
        ),
    )


@transaction.atomic
def set_budget(user, workspace_id, *, ip, monthly_limit, product_limits) -> None:
    """`product_limits` replaces all caps: [{"product_id", "monthly_limit" or None}]."""
    Workspace.objects.select_for_update(no_key=True).filter(pk=workspace_id).first()
    membership = get_workspace_or_404(user, workspace_id).membership
    require(membership, "budget.manage")
    workspace = membership.workspace
    requested = {
        item["product_id"]: item["monthly_limit"]
        for item in product_limits
        if item["monthly_limit"] is not None
    }
    named = {item["product_id"] for item in product_limits}
    if len(named) != len(product_limits):
        raise ValidationError({"product_limits": ["A product appears twice."]})
    products = {p.pk: p for p in Product.objects.filter(workspace=workspace)}
    if named - products.keys():
        raise ValidationError({"product_limits": ["Unknown product."]})

    budget = _locked_budget(workspace.pk)

    def audit(summary, old, new, product=None):
        record(
            workspace,
            Action.BUDGET_CHANGED,
            actor=user,
            ip=ip,
            target=budget,
            target_label=product.name if product else workspace.name,
            summary=summary,
            metadata={
                "from": None if old is None else f"{old:.2f}",
                "to": None if new is None else f"{new:.2f}",
            },
            product=product,
        )

    if budget.monthly_limit != monthly_limit:
        audit("Changed the monthly AI budget", budget.monthly_limit, monthly_limit)
        budget.monthly_limit = monthly_limit
        budget.save(update_fields=["monthly_limit", "updated_at"])

    caps = {cap.product_id: cap for cap in budget.product_caps.all()}
    for product_id in caps.keys() | requested.keys():
        cap, new = caps.get(product_id), requested.get(product_id)
        old = None if cap is None else cap.monthly_limit
        if old == new:
            continue
        product = products[product_id]
        audit(f"Changed the monthly AI budget of {product.name}", old, new, product)
        if new is None:
            cap.delete()
        else:
            ProductBudget.objects.update_or_create(
                product=product, defaults={"budget": budget, "monthly_limit": new}
            )

    # A lower limit can put what is already spent above a threshold.
    month = _period(budget, timezone.now()).month
    _announce(budget, month, None)
    for product_id in requested:
        _announce(budget, month, products[product_id])
