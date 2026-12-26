from rest_framework import serializers

from apps.reports.models import KPI, Cadence, Goal, Objective, Timeframe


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


class GoalWriteSerializer(serializers.Serializer):
    objective = serializers.ChoiceField(choices=Objective.choices)
    objective_text = serializers.CharField(max_length=200, required=False, allow_blank=True)
    kpi = serializers.ChoiceField(choices=KPI.choices)
    kpi_label = serializers.CharField(max_length=100, required=False, allow_blank=True)
    target = serializers.IntegerField(min_value=1, max_value=1_000_000_000)
    cadence = serializers.ChoiceField(choices=Cadence.choices)
    timeframe = serializers.ChoiceField(choices=Timeframe.choices)
    is_primary = serializers.BooleanField(required=False)
