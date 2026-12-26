from rest_framework import serializers

from apps.agent import lifecycle, pipelines
from apps.agent.models import (
    ACTIVE_STATUSES,
    AgentRun,
    AgentStatus,
    RunStatus,
    ScheduledKind,
    StageStatus,
    Trigger,
    Weekday,
)
from apps.core.choices import Language
from apps.core.metrics import MetricSerializer
from apps.products.models import ProductStatus


def _duration(started, finished) -> int | None:
    """Measured, and only once it has ended."""
    if started is None or finished is None:
        return None
    return int((finished - started).total_seconds() * 1000)


def _cost(**kwargs):
    return serializers.DecimalField(max_digits=16, decimal_places=6, **kwargs)


class ErrorInfoSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    retryable = serializers.BooleanField()
    stage = serializers.CharField(allow_null=True)
    scope = serializers.CharField(required=False, help_text="With ai_budget_exceeded only.")
    resets_at = serializers.DateTimeField(required=False, help_text="With ai_budget_exceeded only.")


class TokenUsageSerializer(serializers.Serializer):
    input_tokens = serializers.IntegerField()
    cache_read_tokens = serializers.IntegerField()
    cache_write_tokens = serializers.IntegerField()
    output_tokens = serializers.IntegerField()
    cost = _cost()


class RunUsageSerializer(TokenUsageSerializer):
    calls = serializers.IntegerField()

    def to_representation(self, totals):
        names = {
            name: f"{name}_tokens" for name in ("input", "cache_read", "cache_write", "output")
        }
        return super().to_representation({names.get(k, k): v for k, v in totals.items()})


class StageSerializer(serializers.Serializer):
    name = serializers.CharField()
    label = serializers.CharField()
    position = serializers.IntegerField()
    status = serializers.ChoiceField(choices=StageStatus.choices)
    summary = serializers.CharField(allow_blank=True)
    attempts = serializers.IntegerField()
    started_at = serializers.DateTimeField(allow_null=True)
    finished_at = serializers.DateTimeField(allow_null=True)
    duration_ms = serializers.SerializerMethodField()
    error = serializers.SerializerMethodField()
    usage = serializers.SerializerMethodField()
    left_out = serializers.SerializerMethodField(
        help_text="Keys of the facts from which something could not be verified and was left out."
    )
    check_amounts = serializers.SerializerMethodField(
        help_text="Keys of the facts with an amount under a thousand and no unit, to be checked."
    )

    def get_duration_ms(self, stage) -> int | None:
        return _duration(stage.started_at, stage.finished_at)

    def get_error(self, stage) -> dict | None:
        error = lifecycle.error_of(stage.error_code, stage.name)
        if error:
            error["retryable"] = stage.retryable
        return error

    def get_left_out(self, stage) -> list[str]:
        return stage.flags.get("left_out", [])

    def get_check_amounts(self, stage) -> list[str]:
        return stage.flags.get("check_amounts", [])

    def get_usage(self, stage) -> dict:
        return TokenUsageSerializer(stage).data


class CurrentStageSerializer(serializers.Serializer):
    name = serializers.CharField()
    label = serializers.CharField()
    position = serializers.IntegerField()
    total = serializers.IntegerField()


class RunSerializer(serializers.ModelSerializer):
    number = serializers.CharField(source="ref")
    product_id = serializers.UUIDField()
    trigger = serializers.ChoiceField(choices=Trigger.choices)
    status = serializers.ChoiceField(choices=RunStatus.choices)
    requested_by = serializers.CharField(
        source="requested_by.full_name", default=None, allow_null=True
    )
    duration_ms = serializers.SerializerMethodField()
    current_stage = serializers.SerializerMethodField()
    cancellable = serializers.SerializerMethodField()
    error = serializers.SerializerMethodField()

    class Meta:
        model = AgentRun
        fields = [
            "id",
            "number",
            "product_id",
            "operation",
            "title",
            "trigger",
            "status",
            "requested_by",
            "created_at",
            "started_at",
            "finished_at",
            "duration_ms",
            "current_stage",
            "cancellable",
            "retryable",
            "error",
        ]

    def get_duration_ms(self, run) -> int | None:
        return _duration(run.started_at, run.finished_at)

    def get_current_stage(self, run) -> CurrentStageSerializer(allow_null=True):
        if run.status not in ACTIVE_STATUSES:
            return None
        stages = run.stages.all()
        stage = next((s for s in stages if s.status != StageStatus.COMPLETED), None)
        if stage is None:
            return None
        return {
            "name": stage.name,
            "label": stage.label,
            "position": stage.position,
            "total": len(stages),
        }

    def get_cancellable(self, run) -> bool:
        return run.status in ACTIVE_STATUSES

    def get_error(self, run) -> ErrorInfoSerializer(allow_null=True):
        error = lifecycle.error_of(run.error_code, run.error_stage)
        if error:
            error["retryable"] = run.retryable
            error |= run.error_details or {}
        return error


class WarningSerializer(serializers.Serializer):
    source_id = serializers.UUIDField(allow_null=True)
    url = serializers.CharField(allow_null=True)
    code = serializers.CharField()
    message = serializers.CharField()


class RunDetailSerializer(RunSerializer):
    stages = StageSerializer(many=True)
    nothing_found = serializers.SerializerMethodField(
        help_text="An analysis read text and found no fact in it."
    )
    warnings = WarningSerializer(many=True)
    usage = serializers.SerializerMethodField()
    approval_note = serializers.SerializerMethodField()
    last_event_id = serializers.IntegerField(source="last_sequence")

    class Meta(RunSerializer.Meta):
        fields = [
            *RunSerializer.Meta.fields,
            "stages",
            "warnings",
            "nothing_found",
            "usage",
            "approval_note",
            "last_event_id",
        ]

    def get_nothing_found(self, run) -> bool:
        return any(stage.flags.get("nothing_found") for stage in run.stages.all())

    def get_usage(self, run) -> RunUsageSerializer:
        from apps.agent.selectors import run_usage

        return RunUsageSerializer(run_usage(run)).data

    def get_approval_note(self, run) -> str | None:
        pipeline = pipelines.find(run.operation)
        return pipeline.approval_note if pipeline else None


class RunFilterSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=RunStatus.choices, required=False)
    operation = serializers.CharField(max_length=40, required=False)

    def get_fields(self):
        # "from" is a Python keyword, so these two cannot be class attributes.
        return {
            **super().get_fields(),
            "from": serializers.DateTimeField(required=False, source="start"),
            "to": serializers.DateTimeField(required=False, source="end"),
        }


class AnalysisSerializer(serializers.Serializer):
    source_id = serializers.UUIDField(
        required=False, help_text="Analyze this source only. Absent: the whole product."
    )


class AgentStateSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=AgentStatus.choices)
    paused_at = serializers.DateTimeField(allow_null=True)
    paused_by = serializers.CharField(allow_null=True)


class AgentMetricsSerializer(serializers.Serializer):
    active_runs = MetricSerializer()
    waiting_for_approval = MetricSerializer()
    completed_7d = MetricSerializer()
    failed_or_partial_7d = MetricSerializer()
    ai_cost_month = MetricSerializer()


class AgentSerializer(serializers.Serializer):
    state = AgentStateSerializer()
    autonomy = serializers.ChoiceField(choices=["assisted"])
    current_run = RunSerializer(allow_null=True)
    last_activity_at = serializers.DateTimeField(allow_null=True)
    metrics = AgentMetricsSerializer()


class ActivityRowSerializer(serializers.Serializer):
    product_id = serializers.UUIDField()
    name = serializers.CharField()
    product_status = serializers.ChoiceField(choices=ProductStatus.choices)
    state = AgentStateSerializer()
    current_run = RunSerializer(allow_null=True)
    pending_approvals = MetricSerializer()
    failed_or_partial_7d = MetricSerializer()
    ai_cost_month = MetricSerializer()
    last_activity_at = serializers.DateTimeField(allow_null=True)


class ActivitySerializer(serializers.Serializer):
    results = ActivityRowSerializer(many=True)


class ControlSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    available = serializers.BooleanField()


class ControlsSerializer(serializers.Serializer):
    autonomy = serializers.ChoiceField(choices=["assisted"])
    allowed = ControlSerializer(many=True)
    approval_required = ControlSerializer(many=True)
    restricted = ControlSerializer(many=True)


class AgentPreferencesWriteSerializer(serializers.Serializer):
    content_language = serializers.ChoiceField(
        choices=Language.choices, allow_blank=True, help_text="Blank: the workspace's language."
    )
    planning_day = serializers.ChoiceField(choices=Weekday.choices)
    planning_time = serializers.TimeField(format="%H:%M", input_formats=["%H:%M"])
    report_day = serializers.ChoiceField(choices=Weekday.choices)
    report_time = serializers.TimeField(format="%H:%M", input_formats=["%H:%M"])
    auto_weekly_report = serializers.BooleanField()
    auto_content_drafts = serializers.BooleanField()
    auto_weekly_plan = serializers.BooleanField(
        required=False, help_text="Left out: it stays as it is."
    )
    notify_recommendations = serializers.BooleanField()


class ScheduledAttemptSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=ScheduledKind.choices)
    week_start = serializers.DateField(allow_null=True)
    task_id = serializers.UUIDField(allow_null=True)
    run_id = serializers.UUIDField(allow_null=True)
    reason = serializers.CharField(allow_null=True, help_text="Why nothing was started.")
    at = serializers.DateTimeField()


class AgentPreferencesSerializer(AgentPreferencesWriteSerializer):
    automation = ScheduledAttemptSerializer(many=True)
    effective_content_language = serializers.ChoiceField(choices=Language.choices)
