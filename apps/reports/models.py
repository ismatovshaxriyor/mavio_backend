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


class KpiEntry(TimeStampedUUIDModel):
    """What a person says a manual KPI was on a day. An entry is never edited or deleted: a
    correction is a new one that replaces it, a removal marks it."""

    goal = models.ForeignKey(Goal, models.CASCADE, related_name="entries")
    value = models.PositiveBigIntegerField()
    day = models.DateField()
    note = models.CharField(max_length=500, blank=True)  # where the number is from
    recorded_by_name = models.CharField(max_length=150)
    corrects = models.ForeignKey("self", models.CASCADE, null=True, related_name="+")
    replaced_at = models.DateTimeField(null=True)
    removed_at = models.DateTimeField(null=True)
    removed_by_name = models.CharField(max_length=150, blank=True)

    class Meta:
        ordering = ("-day", "-created_at")

    def __str__(self):
        return f"{self.value} on {self.day}"


class WeeklyReport(TimeStampedUUIDModel):
    """The numbers of one finished week as they were when it was made. It never changes
    (migration 0003); making it again adds a version."""

    product = models.ForeignKey("products.Product", models.CASCADE, related_name="+")
    week_start = models.DateField()  # a Monday of the product
    version = models.PositiveIntegerField()
    data = models.JSONField()
    partial = models.JSONField(default=list)  # what of it is not wholly known
    created_by_name = models.CharField(max_length=150)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["product", "week_start", "version"], name="weekly_report_version"
            )
        ]

    def __str__(self):
        return f"{self.week_start} v{self.version}"


class SummaryStatus(models.TextChoices):
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"


class ReportSummary(TimeStampedUUIDModel):
    """What a model says about one stored report. The report itself never changes."""

    report = models.OneToOneField(WeeklyReport, models.CASCADE, related_name="ai")
    product = models.ForeignKey("products.Product", models.CASCADE, related_name="+")
    status = models.CharField(max_length=7, choices=SummaryStatus)
    error_code = models.CharField(max_length=40, blank=True)
    run_id = models.UUIDField(null=True)
    language = models.CharField(max_length=5)
    summary = models.TextField(blank=True)
    # [{text, figures: [keys], small_sample}], each checked by code
    insights = models.JSONField(default=list)

    def __str__(self):
        return f"summary of {self.report_id}"


class RecommendationStatus(models.TextChoices):
    OPEN = "open"
    TAKEN = "taken"
    DISMISSED = "dismissed"


class Recommendation(TimeStampedUUIDModel):
    """Something a person may take up. It changes nothing by itself."""

    summary = models.ForeignKey(ReportSummary, models.CASCADE, related_name="recommendations")
    product = models.ForeignKey("products.Product", models.CASCADE, related_name="+")
    status = models.CharField(
        max_length=9, choices=RecommendationStatus, default=RecommendationStatus.OPEN
    )
    text = models.CharField(max_length=300)
    expected_effect = models.CharField(max_length=300, blank=True)
    action = models.CharField(max_length=15)  # the kind of card taking it prepares
    details = models.JSONField()  # what the card is prepared from
    grounds = models.JSONField()  # keys of the figures and bottlenecks it rests on
    decided_by_name = models.CharField(max_length=150, blank=True)
    decided_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ("-created_at", "pk")

    def __str__(self):
        return self.text
