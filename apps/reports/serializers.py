from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.core.metrics import MetricSerializer
from apps.reports.models import KPI, Cadence, Goal, Objective, Timeframe
from apps.tracking import selectors as tracking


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


class GoalProgressSerializer(GoalSerializer):
    """A goal with what it has reached, for the goals themselves."""

    current = serializers.SerializerMethodField(
        help_text="Reached this week for a weekly goal, else since the goal was made."
    )

    class Meta(GoalSerializer.Meta):
        fields = [*GoalSerializer.Meta.fields, "current"]

    @extend_schema_field(MetricSerializer)
    def get_current(self, goal):
        return tracking.goal_value(goal)


class GoalWriteSerializer(serializers.Serializer):
    objective = serializers.ChoiceField(choices=Objective.choices)
    objective_text = serializers.CharField(max_length=200, required=False, allow_blank=True)
    kpi = serializers.ChoiceField(choices=KPI.choices)
    kpi_label = serializers.CharField(max_length=100, required=False, allow_blank=True)
    target = serializers.IntegerField(min_value=1, max_value=1_000_000_000)
    cadence = serializers.ChoiceField(choices=Cadence.choices)
    timeframe = serializers.ChoiceField(choices=Timeframe.choices)
    is_primary = serializers.BooleanField(required=False)
