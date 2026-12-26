from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedUUIDModel


class Category(models.TextChoices):
    APPROVAL = "approval"
    AGENT_FAILURE = "agent_failure"
    INTEGRATION = "integration"
    REPORT = "report"
    BUDGET = "budget"
    TEAM = "team"


# Needed for safe operation, so nobody can turn them off.
ALWAYS_ON = frozenset({Category.APPROVAL, Category.AGENT_FAILURE})


class Notification(TimeStampedUUIDModel):
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, models.CASCADE, related_name="+")
    workspace = models.ForeignKey("workspaces.Workspace", models.CASCADE, related_name="+")
    product = models.ForeignKey("products.Product", models.CASCADE, null=True, related_name="+")
    category = models.CharField(max_length=13, choices=Category)
    title = models.CharField(max_length=200)
    body = models.CharField(max_length=500)
    target_type = models.CharField(max_length=40, blank=True)
    target_id = models.CharField(max_length=40, blank=True)
    read_at = models.DateTimeField(null=True)
    dedupe_key = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["recipient", "dedupe_key"],
                condition=~models.Q(dedupe_key=""),
                name="notifications_dedupe",
            ),
        ]
        indexes = [
            models.Index(fields=["recipient", "workspace", "-created_at"], name="notif_inbox"),
        ]


class NotificationPreference(TimeStampedUUIDModel):
    membership = models.ForeignKey(
        "workspaces.Membership", models.CASCADE, related_name="notification_preferences"
    )
    category = models.CharField(max_length=13, choices=Category)
    enabled = models.BooleanField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["membership", "category"], name="notifications_preference_unique"
            ),
        ]
