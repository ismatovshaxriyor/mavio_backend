"""Providers, their models and the order in which they are used. Managed in Django admin only."""

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from apps.core.models import TimeStampedUUIDModel


class Adapter(models.TextChoices):
    ANTHROPIC = "anthropic", "Anthropic (Claude)"
    OPENAI = "openai", "OpenAI"
    GEMINI = "gemini", "Google Gemini"
    OPENAI_COMPATIBLE = "openai_compatible", "OpenAI-compatible service"


class CheckStatus(models.TextChoices):
    OK = "ok", "OK"
    FAILED = "failed", "Failed"


class Alias(models.TextChoices):
    """What the rest of the code asks for. It is all the API ever shows."""

    REASONING = "reasoning-standard"
    FAST = "fast-extract"


class Job(models.TextChoices):
    """What a request is for. A route may give a job its own models; the code states the job
    of every call. Never shown by the API."""

    ANALYSIS = "analysis", "Analysis of a product's site"
    STRATEGY = "strategy", "Strategy: writing and revising it"
    PLAN = "plan", "Weekly plan"
    WRITING = "writing", "Writing a post"
    REVISING = "revising", "Revising a post"
    CHAT = "chat", "Chat"
    CHECKING = "checking", "Checking a post against confirmed facts"
    REPORT = "report", "Weekly report"


class Effort(models.TextChoices):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"
    MAX = "max"


class Capability(models.TextChoices):
    UNKNOWN = "unknown"
    YES = "yes"
    NO = "no"


CAPABILITIES = ("structured_output", "tools", "streaming")


class ProviderCredential(TimeStampedUUIDModel):
    adapter = models.CharField(max_length=17, choices=Adapter)
    name = models.CharField(max_length=100)
    base_url = models.CharField(
        max_length=500, blank=True, help_text="Only for an OpenAI-compatible service."
    )
    encrypted_key = models.TextField(editable=False)
    key_last4 = models.CharField("key ends with", max_length=8, blank=True, editable=False)
    enabled = models.BooleanField(default=True)
    # For customers' own keys later. Routing uses Mavio's own credentials (null) only.
    workspace = models.ForeignKey(
        "workspaces.Workspace", models.CASCADE, null=True, blank=True, related_name="+"
    )
    check_status = models.CharField(max_length=6, choices=CheckStatus, blank=True, editable=False)
    check_result = models.JSONField(null=True, editable=False)
    checked_at = models.DateTimeField(null=True, editable=False)

    class Meta:
        verbose_name = "provider credential"

    def __str__(self):
        return f"{self.name} ({self.adapter})"


PRICES = ("input_price", "output_price", "cache_read_price", "cache_write_price")


def _price(help_text=""):
    return models.DecimalField(
        max_digits=10,
        decimal_places=4,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
        help_text=help_text,
    )


class AIModel(TimeStampedUUIDModel):
    credential = models.ForeignKey(ProviderCredential, models.CASCADE, related_name="models")
    model_id = models.CharField("provider model id", max_length=200)
    display_name = models.CharField(max_length=100)
    # USD per million tokens.
    input_price = _price("USD per million tokens")
    output_price = _price("USD per million tokens")
    cache_read_price = _price("Empty: the input price")
    cache_write_price = _price("Empty: the input price")
    long_prompt_threshold = models.PositiveIntegerField(
        null=True, blank=True, help_text="Prompts above this many tokens use the long prices."
    )
    long_input_price = _price()
    long_output_price = _price()
    long_cache_read_price = _price("Empty: the long input price")
    long_cache_write_price = _price("Empty: the long input price")
    context_window = models.PositiveIntegerField()
    max_output_tokens = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    default_effort = models.CharField(max_length=6, choices=Effort, blank=True)
    structured_output = models.CharField(
        max_length=7, choices=Capability, default=Capability.UNKNOWN
    )
    tools = models.CharField(max_length=7, choices=Capability, default=Capability.UNKNOWN)
    streaming = models.CharField(max_length=7, choices=Capability, default=Capability.UNKNOWN)
    enabled = models.BooleanField(default=False)

    class Meta:
        verbose_name = "AI model"
        constraints = [
            models.UniqueConstraint(fields=["credential", "model_id"], name="ai_model_unique"),
            models.CheckConstraint(
                condition=Q(enabled=False)
                | Q(input_price__isnull=False, output_price__isnull=False),
                name="ai_enabled_model_is_priced",
                violation_error_message="Input and output prices are needed to enable a model.",
            ),
            models.CheckConstraint(
                condition=Q(long_prompt_threshold__isnull=True)
                | Q(long_input_price__isnull=False, long_output_price__isnull=False),
                name="ai_long_prompt_is_priced",
                violation_error_message="A long-prompt threshold needs both long prices.",
            ),
        ]

    def __str__(self):
        return f"{self.display_name} [{self.credential.name}]"

    @property
    def is_priced(self) -> bool:
        return self.input_price is not None and self.output_price is not None


class ModelRoute(TimeStampedUUIDModel):
    alias = models.CharField(max_length=20, choices=Alias)
    # Empty rather than null, so that the uniqueness rules below hold for it too.
    job = models.CharField(
        max_length=10,
        choices=Job,
        blank=True,
        default="",
        db_default="",
        help_text=(
            "Empty: the general route of the alias, for every job. A job's own models are tried "
            "first, in their order, then the general route."
        ),
    )
    model = models.ForeignKey(AIModel, models.CASCADE, related_name="routes")
    position = models.PositiveSmallIntegerField(help_text="Lower is tried first.")

    class Meta:
        ordering = ("alias", "job", "position")
        constraints = [
            models.UniqueConstraint(
                fields=["alias", "job", "position"], name="ai_route_job_position_unique"
            ),
            models.UniqueConstraint(
                fields=["alias", "job", "model"], name="ai_route_job_model_unique"
            ),
        ]

    def __str__(self):
        job = f" ({self.job})" if self.job else ""
        return f"{self.alias}{job} #{self.position}: {self.model}"

    def clean(self):
        if self.model_id and not self.model.is_priced:
            raise ValidationError({"model": "A model without prices cannot be routed to."})
