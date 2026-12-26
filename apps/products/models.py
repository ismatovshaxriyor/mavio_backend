from django.db import models

from apps.core.models import TimeStampedUUIDModel
from apps.core.validators import validate_timezone


class ProductStatus(models.TextChoices):
    ACTIVE = "active"
    ARCHIVED = "archived"


class BusinessModel(models.TextChoices):
    B2B_SAAS = "b2b_saas_subscription", "B2B SaaS subscription"
    B2C = "b2c_subscription", "B2C subscription"
    FREEMIUM = "freemium_usage_based", "Freemium or usage based"
    ONE_TIME = "one_time_purchase", "One-time purchase"


class Product(TimeStampedUUIDModel):
    workspace = models.ForeignKey("workspaces.Workspace", models.CASCADE, related_name="products")
    name = models.CharField(max_length=150)
    website_url = models.URLField(max_length=500, blank=True)
    # Derived from website_url, for searching.
    domain = models.CharField(max_length=253, blank=True)
    description = models.CharField(max_length=2000, blank=True)
    category = models.CharField(max_length=100, blank=True)
    business_model = models.CharField(max_length=21, choices=BusinessModel, blank=True)
    target_market = models.CharField(max_length=200, blank=True)
    timezone = models.CharField(max_length=64, default="UTC", validators=[validate_timezone])
    icon = models.CharField(max_length=100, blank=True)  # name in the private storage
    status = models.CharField(max_length=10, choices=ProductStatus, default=ProductStatus.ACTIVE)
    archived_at = models.DateTimeField(null=True)

    def __str__(self):
        return self.name


class OnboardingMode(models.TextChoices):
    WEBSITE = "website"
    MANUAL = "manual"


class Onboarding(TimeStampedUUIDModel):
    """Where the setup wizard stands. The data itself lives in the real resources."""

    product = models.OneToOneField(Product, models.CASCADE, related_name="onboarding")
    mode = models.CharField(max_length=7, choices=OnboardingMode, default=OnboardingMode.MANUAL)
    current_step = models.PositiveSmallIntegerField(default=1)
    completed_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(current_step__gte=1, current_step__lte=7),
                name="products_onboarding_step",
            ),
        ]

    def __str__(self):
        return f"onboarding of {self.product_id}"
