from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import TimeStampedUUIDModel


class SourceType(models.TextChoices):
    WEBSITE = "website"
    PAGE = "page"
    DOCUMENT = "document"
    NOTE = "note"


class SourceStatus(models.TextChoices):
    PROCESSING = "processing"
    READY = "ready"
    PARTIAL = "partial"
    # Only for code that really saw the content change; nothing detects that yet.
    OUTDATED = "outdated"
    FAILED = "failed"


class KnowledgeSource(TimeStampedUUIDModel):
    product = models.ForeignKey("products.Product", models.CASCADE, related_name="sources")
    type = models.CharField(max_length=8, choices=SourceType)
    label = models.CharField(max_length=200)
    url = models.CharField(max_length=2000, blank=True)
    file = models.CharField(max_length=100, blank=True)  # name in the private storage
    file_name = models.CharField(max_length=255, blank=True)  # as uploaded, for display only
    file_size = models.PositiveIntegerField(null=True)
    text = models.TextField(blank=True)
    content_hash = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=10, choices=SourceStatus)
    error_code = models.CharField(max_length=40, blank=True)
    pages = models.JSONField(default=list)
    last_synced_at = models.DateTimeField(null=True)
    # The attempt whose result may still be written.
    sync_id = models.UUIDField(null=True)
    sync_started_at = models.DateTimeField(null=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["sync_started_at"],
                condition=models.Q(status="processing"),
                name="intel_source_processing",
            )
        ]

    def __str__(self):
        return self.label


class FactKey(models.TextChoices):
    PRODUCT_SUMMARY = "product_summary", "Product summary"
    VALUE_PROPOSITION = "value_proposition", "Value proposition"
    KEY_FEATURES = "key_features", "Key features"
    CATEGORY = "category", "Category"
    PRICING = "pricing", "Pricing"
    DIFFERENTIATORS = "differentiators", "Differentiators"
    # What the product does not do, where it is not available, what is only planned, has ended
    # or is not proven. Every generation is told, confirmed or not.
    LIMITATIONS = "limitations", "Limitations"
    OTHER = "other", "Other"


class Origin(models.TextChoices):
    SOURCE = "source"
    AI = "ai"
    USER = "user"


class ReviewStatus(models.TextChoices):
    NEEDS_REVIEW = "needs_review"
    CONFIRMED = "confirmed"


class Fact(TimeStampedUUIDModel):
    product = models.ForeignKey("products.Product", models.CASCADE, related_name="facts")
    key = models.CharField(max_length=20, choices=FactKey)
    label = models.CharField(max_length=120)
    value = models.JSONField()  # text, or a list of strings for the keys in values.LIST_KEYS
    origin = models.CharField(max_length=6, choices=Origin)
    status = models.CharField(max_length=12, choices=ReviewStatus)
    source = models.ForeignKey(
        KnowledgeSource, models.SET_NULL, null=True, blank=True, related_name="facts"
    )
    evidence_url = models.CharField(max_length=2000, blank=True)
    # The words of the source a detected value rests on.
    evidence_quote = models.CharField(max_length=300, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, related_name="+"
    )
    confirmed_at = models.DateTimeField(null=True)
    version = models.PositiveIntegerField(default=1)
    # Values a person replaced or refused; detecting one again raises nothing.
    rejected_values = models.JSONField(default=list)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["product", "key"],
                condition=~models.Q(key="other"),
                name="intel_one_fact_per_key",
            ),
        ]

    def __str__(self):
        return self.label


class ConflictStatus(models.TextChoices):
    OPEN = "open"
    RESOLVED = "resolved"


class Resolution(models.TextChoices):
    KEEP = "keep"
    ACCEPT = "accept"


class FactConflict(TimeStampedUUIDModel):
    """A detected value that waits for a person: it differs from a confirmed fact, or another
    source said something else than the value proposed."""

    product = models.ForeignKey("products.Product", models.CASCADE, related_name="+")
    fact = models.ForeignKey(Fact, models.CASCADE, related_name="conflicts")
    detected_value = models.JSONField()
    origin = models.CharField(max_length=6, choices=Origin)
    source = models.ForeignKey(
        KnowledgeSource, models.SET_NULL, null=True, blank=True, related_name="conflicts"
    )
    evidence_url = models.CharField(max_length=2000, blank=True)
    evidence_quote = models.CharField(max_length=300, blank=True)
    detected_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=8, choices=ConflictStatus, default=ConflictStatus.OPEN)
    resolution = models.CharField(max_length=6, choices=Resolution, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, related_name="+"
    )
    resolved_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["fact"],
                condition=models.Q(status="open"),
                name="intel_one_open_conflict",
            ),
        ]

    def __str__(self):
        return f"conflict on {self.fact_id}"


class AudienceKind(models.TextChoices):
    PRIMARY = "primary"
    SECONDARY = "secondary"


class Audience(TimeStampedUUIDModel):
    product = models.ForeignKey("products.Product", models.CASCADE, related_name="audiences")
    kind = models.CharField(max_length=9, choices=AudienceKind)
    name = models.CharField(max_length=200)
    pain_points = models.JSONField(default=list)
    desired_outcomes = models.JSONField(default=list)
    buying_triggers = models.JSONField(default=list)
    origin = models.CharField(max_length=6, choices=Origin)
    status = models.CharField(max_length=12, choices=ReviewStatus)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["product"],
                condition=models.Q(kind="primary"),
                name="intel_one_primary_audience",
            ),
        ]

    def __str__(self):
        return self.name


class Competitor(TimeStampedUUIDModel):
    """Entered by people, or named on the product's own pages and found by the analysis."""

    product = models.ForeignKey("products.Product", models.CASCADE, related_name="competitors")
    name = models.CharField(max_length=150)
    url = models.CharField(max_length=500, blank=True)
    notes = models.CharField(max_length=2000, blank=True)
    difference = models.CharField(max_length=2000, blank=True)
    origin = models.CharField(max_length=6, choices=Origin, default=Origin.USER)

    def __str__(self):
        return self.name


class Tone(models.TextChoices):
    CLEAR_TECHNICAL = "clear_technical", "Clear and technical"
    WARM_FOUNDER = "warm_founder_led", "Warm and founder-led"
    DIRECT_CONCISE = "direct_concise", "Direct and concise"
    PLAYFUL = "playful", "Playful"


class BrandGuideline(TimeStampedUUIDModel):
    product = models.OneToOneField("products.Product", models.CASCADE, related_name="brand")
    tone = models.CharField(max_length=16, choices=Tone, blank=True)
    preferred_terms = models.JSONField(default=list)
    avoided_terms = models.JSONField(default=list)

    def __str__(self):
        return f"brand of {self.product_id}"


class Dismissal(TimeStampedUUIDModel):
    """A detected suggestion that a person dropped, so that it is not proposed again."""

    product = models.ForeignKey("products.Product", models.CASCADE, related_name="+")
    kind = models.CharField(max_length=20)  # a fact key, "audience" or "competitor"
    digest = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["product", "kind", "digest"], name="intel_one_dismissal"
            ),
        ]

    def __str__(self):
        return f"dismissed {self.kind}"
