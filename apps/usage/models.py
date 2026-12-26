"""Budgets and what was spent against them. USD is the only measure."""

from django.core.validators import MinValueValidator
from django.db import models

from apps.ai.models import Adapter, Job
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


def rate():
    """USD per million tokens, as charged."""
    return models.DecimalField(max_digits=10, decimal_places=4, null=True)


class PaidRequest(TimeStampedUUIDModel):
    """Who was asked and at what price. Empty on rows from before this was recorded: unknown,
    never guessed. The credential is a copy, not a link: it outlives the credential."""

    adapter = models.CharField(
        "provider", max_length=17, choices=Adapter, blank=True, default="", db_default=""
    )
    credential_id = models.UUIDField(null=True)
    credential_name = models.CharField(
        "credential", max_length=100, blank=True, default="", db_default=""
    )
    input_rate = rate()
    output_rate = rate()
    cache_read_rate = rate()
    cache_write_rate = rate()
    image_rate = rate()  # per million image output tokens
    per_image_rate = models.DecimalField(max_digits=10, decimal_places=6, null=True)
    # On a reservation: what to record if nothing is ever heard of the call.
    image_tokens = models.PositiveIntegerField(default=0, db_default=0)
    images = models.PositiveIntegerField(default=0, db_default=0)

    class Meta:
        abstract = True


class Spending(PaidRequest):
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
    job = models.CharField(max_length=10, choices=Job, blank=True, default="", db_default="")
    # Asked because an earlier candidate failed or was skipped.
    fallback = models.BooleanField(null=True)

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
    # Set only when the cost was limited to what had been reserved: then `cost` is this, and
    # the tokens at the rates come to more.
    cost_cap = money(null=True)
    # Of the provider request, on its last record.
    duration_ms = models.PositiveIntegerField(null=True)

    class Meta:
        permissions = [("view_spending", "Can see what AI costs, across all workspaces")]
        indexes = [
            models.Index(fields=["workspace", "month"], name="usage_record_month"),
            models.Index(fields=["workspace", "-created_at"], name="usage_record_time"),
            models.Index(
                fields=["run_ref"], condition=~models.Q(run_ref=""), name="usage_record_run"
            ),
        ]


class PlatformRecord(PaidRequest):
    """What Mavio spent for itself (credential checks): no workspace and no budget. A table of
    its own, so that every workspace query and budget sum stays as it is. Append-only
    (migration 0005)."""

    model_id = models.CharField(max_length=200)
    input_tokens = models.PositiveIntegerField(default=0)
    cache_read_tokens = models.PositiveIntegerField(default=0)
    cache_write_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    cost = money()
    status = models.CharField(max_length=9, choices=UsageStatus)
    duration_ms = models.PositiveIntegerField(null=True)


class ProviderStatement(TimeStampedUUIDModel):
    """What a provider says it charged for one credential in one UTC month, entered by the
    operator to be compared with what was recorded."""

    credential_id = models.UUIDField()
    credential_name = models.CharField("credential", max_length=100)
    adapter = models.CharField("provider", max_length=17, choices=Adapter)
    month = models.DateField()
    until = models.DateField(editable=False)  # the first day of the next month
    charged = money(validators=[MinValueValidator(0)])
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ("-month", "credential_name")
        constraints = [
            models.UniqueConstraint(
                fields=["credential_id", "month"], name="usage_statement_unique"
            )
        ]

    def __str__(self):
        return f"{self.credential_name} {self.month:%Y-%m}"
