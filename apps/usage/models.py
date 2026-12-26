"""Budgets and what was spent against them. USD is the only measure."""

from django.core.validators import MinValueValidator
from django.db import models

from apps.core.models import TimeStampedUUIDModel


class Operation(models.TextChoices):
    PRODUCT_ANALYSIS = "product_analysis"
    STRATEGY_PLANNING = "strategy_planning"
    CONTENT_GENERATION = "content_generation"
    REPORTING = "reporting"
    CHAT = "chat"


class UsageStatus(models.TextChoices):
    RECORDED = "recorded"
    PARTIAL = "partial"  # the call failed; the provider's own token counts
    ESTIMATED = "estimated"  # the outcome is unknown


def money(**kwargs):
    return models.DecimalField(max_digits=16, decimal_places=8, **kwargs)


class Budget(TimeStampedUUIDModel):
    """Its row is the lock under which money is reserved and settled."""

    workspace = models.OneToOneField("workspaces.Workspace", models.CASCADE, related_name="budget")
    monthly_limit = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(0)]
    )
    # The running period and the time zone it was opened with, so that changing the workspace's
    # time zone takes effect with the next month and never resets the current one.
    period_start = models.DateTimeField(null=True)
    period_end = models.DateTimeField(null=True)
    month = models.DateField(null=True)


class ProductBudget(TimeStampedUUIDModel):
    budget = models.ForeignKey(Budget, models.CASCADE, related_name="product_caps")
    product = models.OneToOneField("products.Product", models.CASCADE, related_name="+")
    monthly_limit = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(0)]
    )


class Spending(TimeStampedUUIDModel):
    """What a reservation and the record that settles it have in common."""

    product = models.ForeignKey("products.Product", models.SET_NULL, null=True, related_name="+")
    # Kept when the product is deleted and `product` becomes null, so that the numbers do not
    # become visible to members who could not see the product.
    product_scoped = models.BooleanField()
    product_name = models.CharField(max_length=150, blank=True)
    operation = models.CharField(max_length=20, choices=Operation)
    alias = models.CharField(max_length=20)
    model_id = models.CharField(max_length=200)
    run_ref = models.CharField(max_length=64, blank=True)
    month = models.DateField()

    class Meta:
        abstract = True


class UsageReservation(Spending):
    """Money held while a call runs. Deleted when the call is settled."""

    workspace = models.ForeignKey("workspaces.Workspace", models.CASCADE, related_name="+")
    amount = money()
    # What to record if nothing is ever heard of the call.
    input_tokens = models.PositiveIntegerField()
    estimated_cost = money()
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        indexes = [models.Index(fields=["workspace", "month"], name="usage_reserved_month")]


class UsageRecord(Spending):
    """Append-only: a database trigger rejects every update and delete (migration 0002)."""

    workspace = models.ForeignKey("workspaces.Workspace", models.PROTECT, related_name="+")
    input_tokens = models.PositiveIntegerField(default=0)
    cache_read_tokens = models.PositiveIntegerField(default=0)
    cache_write_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    cost = money()
    status = models.CharField(max_length=9, choices=UsageStatus)

    class Meta:
        indexes = [
            models.Index(fields=["workspace", "month"], name="usage_record_month"),
            models.Index(fields=["workspace", "-created_at"], name="usage_record_time"),
            models.Index(
                fields=["run_ref"], condition=~models.Q(run_ref=""), name="usage_record_run"
            ),
        ]
