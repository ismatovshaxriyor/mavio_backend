from django.db import models
from django.db.models import Q

from apps.core.models import TimeStampedUUIDModel


class ConnectionStatus(models.TextChoices):
    INCOMPLETE = "incomplete"  # a bot, no channel yet
    CONNECTED = "connected"
    DEGRADED = "degraded"  # Telegram did not answer the last check
    AUTH_FAILED = "auth_failed"
    PERMISSION_MISSING = "permission_missing"
    DISCONNECTED = "disconnected"


class TelegramConnection(TimeStampedUUIDModel):
    """The bot and the one channel of a product. The token is encrypted and never read out."""

    product = models.OneToOneField("products.Product", models.CASCADE, related_name="telegram")
    status = models.CharField(
        max_length=18, choices=ConnectionStatus, default=ConnectionStatus.INCOMPLETE
    )
    token_encrypted = models.TextField(blank=True)
    token_hint = models.CharField(max_length=12, blank=True)
    bot_id = models.BigIntegerField(null=True)
    bot_username = models.CharField(max_length=64, blank=True)
    bot_name = models.CharField(max_length=128, blank=True)
    # The id Telegram returned, not what was typed. Kept after a disconnect, so that coming
    # back with another channel is seen as a change.
    channel_id = models.BigIntegerField(null=True)
    channel_title = models.CharField(max_length=255, blank=True)
    channel_username = models.CharField(max_length=64, blank=True)
    verified_at = models.DateTimeField(null=True)
    checked_at = models.DateTimeField(null=True)
    failure_code = models.CharField(max_length=40, blank=True)
    failures = models.PositiveIntegerField(default=0)  # checks failed in a row
    # Grows with every change a person makes: a check that started before it is thrown away.
    revision = models.PositiveIntegerField(default=0)
    preferred_days = models.JSONField(default=list)
    window_from = models.TimeField(null=True)
    window_to = models.TimeField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~Q(status="disconnected") | Q(token_encrypted=""),
                name="telegram_disconnected_keeps_no_token",
            )
        ]

    def __str__(self):
        return f"Telegram of {self.product_id}"
