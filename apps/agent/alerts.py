"""Something the clock was to do did not happen, and nobody was there to see it: those who can
act are told, once per cause and product in a day."""

from django.utils import timezone

from apps.agent import errors
from apps.notifications.models import Category
from apps.notifications.services import notify

# Nothing to act on: the work is there or under way already, or a person paused the agent.
HARMLESS = frozenset({"week_planned", "run_in_progress", "agent_paused"})
_WHY = {
    "strategy_not_active": "There is no approved strategy.",
    "outside_strategy_period": "The strategy does not cover the week.",
    "ai_budget_exceeded": "The AI budget is used up.",
    "ai_not_configured": "No AI model is set up.",
    "content_limit_reached": "The product has too many posts.",
}


def unattended(product, cause: str, *, target_type="product", target_id=None) -> None:
    if not cause or cause in HARMLESS:
        return
    notify(
        product.workspace,
        Category.AGENT_FAILURE,
        "Automatic work did not happen",
        f"{product.name}: {_WHY.get(cause) or errors.message(cause)}",
        permission="product.manage",
        product=product,
        target_type=target_type,
        target_id=target_id or product.pk,
        dedupe_key=f"unattended:{product.pk}:{cause}:{timezone.now().date()}",
    )
