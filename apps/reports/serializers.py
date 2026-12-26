from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.core.metrics import MetricSerializer
from apps.reports import goals
from apps.reports.models import (
    KPI,
    Cadence,
    Goal,
    KpiEntry,
    Objective,
    Timeframe,
    WeeklyReport,
)


class GoalSerializer(serializers.ModelSerializer):
    class Meta:
        model = Goal
        fields = [
            "id",
            "objective",
            "objective_text",
            "kpi",
            "kpi_label",
            "target",
            "cadence",
            "timeframe",
            "is_primary",
            "created_at",
            "updated_at",
        ]


class ProgressSerializer(serializers.Serializer):
    def get_fields(self):
        return {
            "current": MetricSerializer(),
            "from": serializers.DateField(),
            "to": serializers.DateField(allow_null=True),
            "percent": serializers.FloatField(allow_null=True),
            "expected": serializers.FloatField(allow_null=True),
            "pace": serializers.ChoiceField(
                choices=[
                    "achieved",
                    "on_track",
                    "behind",
                    "missed",
                    "no_deadline",
                    "not_available",
                ]
            ),
        }


class GoalProgressSerializer(GoalSerializer):
    """A goal with what it has reached, for the goals themselves."""

    current = serializers.SerializerMethodField(
        help_text="Reached this week for a weekly goal, else since the goal was made."
    )
    progress = serializers.SerializerMethodField()

    class Meta(GoalSerializer.Meta):
        fields = [*GoalSerializer.Meta.fields, "current", "progress"]

    def _progress(self, goal):
        known = self.context.get("progress")
        if known is None or goal.pk not in known:
            known = goals.progress(goal.product, [goal])
        return known[goal.pk]

    @extend_schema_field(MetricSerializer)
    def get_current(self, goal):
        return self._progress(goal)["current"]

    @extend_schema_field(ProgressSerializer)
    def get_progress(self, goal):
        return self._progress(goal)


class GoalWriteSerializer(serializers.Serializer):
    objective = serializers.ChoiceField(choices=Objective.choices)
    objective_text = serializers.CharField(max_length=200, required=False, allow_blank=True)
    kpi = serializers.ChoiceField(choices=KPI.choices)
    kpi_label = serializers.CharField(max_length=100, required=False, allow_blank=True)
    target = serializers.IntegerField(min_value=1, max_value=1_000_000_000)
    cadence = serializers.ChoiceField(choices=Cadence.choices)
    timeframe = serializers.ChoiceField(choices=Timeframe.choices)
    is_primary = serializers.BooleanField(required=False)


class EntrySerializer(serializers.ModelSerializer):
    state = serializers.SerializerMethodField()

    class Meta:
        model = KpiEntry
        fields = [
            "id",
            "value",
            "day",
            "note",
            "recorded_by_name",
            "corrects",
            "state",
            "removed_by_name",
            "created_at",
        ]

    @extend_schema_field(serializers.ChoiceField(choices=["standing", "replaced", "removed"]))
    def get_state(self, entry):
        if entry.removed_at:
            return "removed"
        return "replaced" if entry.replaced_at else "standing"


class EntryWriteSerializer(serializers.Serializer):
    value = serializers.IntegerField(min_value=0, max_value=10**12)
    day = serializers.DateField()
    note = serializers.CharField(max_length=500, required=False, allow_blank=True)


# Reports. These describe the data that `figures` builds.


class RangeSerializer(serializers.Serializer):
    def get_fields(self):
        # "from" is a Python keyword.
        return {
            "from": serializers.DateField(required=False, source="first"),
            "to": serializers.DateField(required=False, source="last"),
        }


class ReportQuerySerializer(RangeSerializer):
    def get_fields(self):
        return {**super().get_fields(), "compare": serializers.BooleanField(required=False)}


class PeriodSerializer(serializers.Serializer):
    def get_fields(self):
        return {"from": serializers.DateField(), "to": serializers.DateField()}


class ComparisonResultSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=["available", "comparison_unavailable"])
    absolute = serializers.FloatField(allow_null=True)
    percent = serializers.FloatField(allow_null=True)
    reason = serializers.CharField(allow_null=True)


class MetricRowSerializer(serializers.Serializer):
    key = serializers.CharField()
    current = MetricSerializer()
    previous = MetricSerializer(allow_null=True)
    comparison = ComparisonResultSerializer(allow_null=True)


class DayClicksSerializer(serializers.Serializer):
    day = serializers.DateField()
    clicks = serializers.IntegerField(allow_null=True)


class DefinitionSerializer(serializers.Serializer):
    key = serializers.CharField()
    name = serializers.CharField()
    unit = serializers.CharField()
    source = serializers.CharField(allow_null=True)
    definition = serializers.CharField()
    limitation = serializers.CharField()


class PerformanceOverviewSerializer(serializers.Serializer):
    period = PeriodSerializer()
    previous_period = PeriodSerializer(allow_null=True)
    time_zone = serializers.CharField()
    tracking_since = serializers.DateField(allow_null=True)
    metrics = MetricRowSerializer(many=True)
    clicks_by_day = DayClicksSerializer(many=True)


class PerformanceWithDefinitionsSerializer(PerformanceOverviewSerializer):
    definitions = DefinitionSerializer(many=True)


class PostResultSerializer(serializers.Serializer):
    content_id = serializers.UUIDField()
    number = serializers.CharField()
    title = serializers.CharField()
    pillar = serializers.CharField(allow_blank=True)
    post_type = serializers.CharField()
    published_at = serializers.DateTimeField()
    confirmed_by = serializers.ChoiceField(choices=["telegram", "person"])
    url = serializers.CharField(allow_null=True)
    tracked = serializers.BooleanField()
    clicks = MetricSerializer()
    clicks_by_day = DayClicksSerializer(many=True)


class ContentReportSerializer(serializers.Serializer):
    period = PeriodSerializer()
    time_zone = serializers.CharField()
    tracked_clicks = MetricSerializer()
    posts_with_tracked_links = serializers.IntegerField()
    posts_without_tracked_links = serializers.IntegerField()
    posts = PostResultSerializer(many=True)
    more_posts = serializers.BooleanField()


class BottleneckSerializer(serializers.Serializer):
    kind = serializers.CharField()
    id = serializers.UUIDField()
    label = serializers.CharField()
    since = serializers.DateTimeField(allow_null=True)
    reason = serializers.CharField(allow_null=True)


class ExecutionSerializer(serializers.Serializer):
    period = PeriodSerializer()
    time_zone = serializers.CharField()
    as_of = serializers.DateTimeField()
    tasks = serializers.JSONField()
    publications = serializers.DictField(child=serializers.IntegerField())
    posts_waiting_for_approval = serializers.IntegerField()
    approval_wait_hours = MetricSerializer()
    bottlenecks = BottleneckSerializer(many=True)
    rules = serializers.DictField(child=serializers.CharField())


class ProductResultSerializer(serializers.Serializer):
    product_id = serializers.UUIDField()
    name = serializers.CharField()
    archived = serializers.BooleanField()
    time_zone = serializers.CharField()
    period = PeriodSerializer()
    published_posts = MetricSerializer()
    planned_tasks = MetricSerializer()
    completed_tasks = MetricSerializer()
    tracked_clicks = MetricSerializer()
    posts_waiting_for_approval = serializers.IntegerField()
    execution_problems = serializers.DictField(child=serializers.IntegerField())


class WeeklyReportSerializer(serializers.ModelSerializer):
    week_end = serializers.SerializerMethodField()
    partial = serializers.JSONField()
    summary = serializers.SerializerMethodField(help_text="A few of its numbers, for the list.")

    class Meta:
        model = WeeklyReport
        fields = [
            "id",
            "week_start",
            "week_end",
            "version",
            "partial",
            "summary",
            "created_by_name",
            "created_at",
        ]

    @extend_schema_field(serializers.DateField())
    def get_week_end(self, report):
        return report.data["week_end"]

    @extend_schema_field(MetricRowSerializer(many=True))
    def get_summary(self, report):
        shown = ("published_posts", "tracked_clicks", "completed_tasks", "planned_tasks")
        return [row for row in report.data["overview"]["metrics"] if row["key"] in shown]


class SnapshotSerializer(serializers.Serializer):
    week_start = serializers.DateField()
    week_end = serializers.DateField()
    time_zone = serializers.CharField()
    plan = serializers.JSONField(allow_null=True)
    overview = PerformanceOverviewSerializer()
    content = ContentReportSerializer()
    execution = ExecutionSerializer()
    goals = serializers.JSONField()
    definitions = DefinitionSerializer(many=True)


class WeeklyReportDetailSerializer(WeeklyReportSerializer):
    data = serializers.SerializerMethodField()

    class Meta(WeeklyReportSerializer.Meta):
        fields = [*WeeklyReportSerializer.Meta.fields, "data"]

    @extend_schema_field(SnapshotSerializer)
    def get_data(self, report):
        return report.data


class WeeklyReportRequestSerializer(serializers.Serializer):
    week_start = serializers.DateField(required=False, help_text="A Monday of a finished week.")


class ExportSerializer(serializers.Serializer):
    separator = serializers.ChoiceField(
        choices=["comma", "semicolon"], default="comma", help_text="Of the columns."
    )
