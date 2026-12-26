"""Spending without a provider."""

from decimal import Decimal

from apps.ai.pricing import Price, Rates
from apps.ai.types import Usage
from apps.usage import services
from apps.usage.models import Budget

# One dollar per thousand tokens, so amounts are easy to read.
PRICE = Price(Rates(Decimal(1000), Decimal(1000), None, None), None, None)
PRICES = {"model-a": PRICE}


def set_limit(workspace, limit) -> Budget:
    budget = services.create_budget(workspace)
    Budget.objects.filter(pk=budget.pk).update(monthly_limit=Decimal(limit))
    return budget


def make_spend(workspace, product=None, **values) -> services.Spend:
    fields = {
        "operation": "content_generation",
        "alias": "reasoning-standard",
        "model_id": "model-a",
        **values,
    }
    return services.Spend(workspace=workspace, product=product, **fields)


def estimate(dollars, input_tokens=100) -> services.Estimate:
    return services.Estimate(Decimal(dollars), input_tokens)


def pay(workspace, dollars, product=None, **values) -> None:
    """A finished call that cost `dollars`."""
    tokens = int(Decimal(dollars) * 1000)
    spend = make_spend(workspace, product, **values)
    with services.metered(spend, estimate(dollars, 0), PRICES) as meter:
        meter.attempts = [("model-a", Usage(output=tokens))]
