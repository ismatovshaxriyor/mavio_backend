from django.db import models

from apps.core.models import TimeStampedUUIDModel


class Objective(models.TextChoices):
    GROW_SIGNUPS = "grow_signups"
    COMMUNITY_AWARENESS = "community_awareness"
    LAUNCH_FEATURE = "launch_feature"
    EDUCATE_USERS = "educate_users"
    OTHER = "other"


class KPI(models.TextChoices):
    TRACKED_CLICKS = "tracked_clicks"
    PUBLISHED_POSTS = "published_posts"
    MANUAL = "manual"


class Cadence(models.TextChoices):
    WEEKLY = "weekly"
    TOTAL = "total"


class Timeframe(models.TextChoices):
    DAYS_30 = "30_days", "30 days"
    DAYS_90 = "90_days", "90 days"
    ONGOING = "ongoing", "Ongoing"


class Goal(TimeStampedUUIDModel):
    product = models.ForeignKey("products.Product", models.CASCADE, related_name="goals")
    objective = models.CharField(max_length=20, choices=Objective)
    objective_text = models.CharField(max_length=200, blank=True)
    kpi = models.CharField(max_length=15, choices=KPI)
    kpi_label = models.CharField(max_length=100, blank=True)
    target = models.PositiveIntegerField()
    cadence = models.CharField(max_length=6, choices=Cadence)
    timeframe = models.CharField(max_length=7, choices=Timeframe)
    is_primary = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["product"],
                condition=models.Q(is_primary=True),
                name="reports_one_primary_goal",
            ),
        ]

    def __str__(self):
        return self.objective
