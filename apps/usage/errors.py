from rest_framework import status

from apps.core.errors import APIError


class BudgetExceeded(APIError):
    """402: unlike 429 it must not be retried, unlike 403 the role is not the reason."""

    def __init__(self, scope: str, *, resets_at, limit=None, spent=None, product_id=None):
        details = {"scope": scope, "resets_at": resets_at.isoformat().replace("+00:00", "Z")}
        if product_id is not None:
            details["product_id"] = str(product_id)
        if limit is not None:
            details |= {"limit": f"{limit:.2f}", "spent": f"{spent:.2f}"}
        super().__init__(
            "ai_budget_exceeded",
            "The monthly AI budget is used up.",
            status.HTTP_402_PAYMENT_REQUIRED,
            details,
        )
