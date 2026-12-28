import uuid

from django.conf import settings
from django.db import models


class TimeStampedUUIDModel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class IdempotencyRecord(TimeStampedUUIDModel):
    """The stored answer to a POST that carried an Idempotency-Key. Never holds secrets."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, models.CASCADE, related_name="+")
    endpoint = models.CharField(max_length=255)
    key = models.CharField(max_length=200)
    request_hash = models.CharField(max_length=64)
    status_code = models.PositiveSmallIntegerField(null=True)
    response = models.JSONField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "endpoint", "key"], name="core_idempotency_unique"
            ),
        ]

    def __str__(self):
        return self.endpoint


class BackupDelivery(TimeStampedUUIDModel):
    """Where the nightly backup is copied to: a Telegram chat of the operators. At most one row.
    The files are encrypted before they get here; the passphrase is not known to the application."""

    token_encrypted = models.TextField(editable=False)
    token_last4 = models.CharField("token ends with", max_length=8, blank=True, editable=False)
    bot_name = models.CharField("bot", max_length=100, blank=True, editable=False)
    chat_id = models.CharField(
        "chat id",
        max_length=32,
        blank=True,
        help_text="Leave empty: it is found once somebody has written to the bot.",
    )
    chat_name = models.CharField("chat", max_length=200, blank=True, editable=False)
    enabled = models.BooleanField(default=True)
    watched_from = models.DateTimeField(null=True, editable=False)
    last_sent_at = models.DateTimeField("last copy sent", null=True, editable=False)
    last_file = models.CharField(max_length=100, blank=True, editable=False)
    last_error = models.CharField(max_length=300, blank=True, editable=False)

    class Meta:
        verbose_name = "backup to Telegram"
        verbose_name_plural = "backup to Telegram"

    def __str__(self):
        return self.bot_name or "Backup to Telegram"
