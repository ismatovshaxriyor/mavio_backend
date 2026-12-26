from datetime import timedelta

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.content import selectors as content
from apps.tasks import services
from apps.tasks.models import AssigneeType, Channel, Priority, Task, TaskStatus, TaskType

MAX_CALENDAR_DAYS = 62
CANCEL_SCOPES = ["attempt", "task"]


class AwareDateTimeField(serializers.DateTimeField):
    """A time without an offset would silently be read as UTC."""

    def to_internal_value(self, value):
        if isinstance(value, str) and (parsed := parse_datetime(value)) is not None:
            if parsed.tzinfo is None:
                raise serializers.ValidationError("Include the offset, for example Z or +05:00.")
        return super().to_internal_value(value)


class TaskWriteSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=200)
    description = serializers.CharField(max_length=2000, allow_blank=True, required=False)
    type = serializers.ChoiceField(choices=TaskType.choices)
    priority = serializers.ChoiceField(choices=Priority.choices, required=False)
    assignee_type = serializers.ChoiceField(choices=AssigneeType.choices)
    assignee_id = serializers.UUIDField(required=False, allow_null=True)
    channel = serializers.ChoiceField(choices=Channel.choices, required=False)
    expected_output = serializers.CharField(max_length=500, allow_blank=True, required=False)
    deadline_at = AwareDateTimeField(required=False, allow_null=True)
    depends_on = serializers.ListField(child=serializers.UUIDField(), max_length=20, required=False)


class TaskCreateSerializer(TaskWriteSerializer):
    plan_id = serializers.UUIDField(required=False)
    scheduled_at = AwareDateTimeField(required=False, allow_null=True)
    approve = serializers.BooleanField(default=False)


class TaskEditSerializer(TaskWriteSerializer):
    version = serializers.IntegerField(min_value=1)


class VersionSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)


class ScheduleSerializer(VersionSerializer):
    scheduled_at = AwareDateTimeField(allow_null=True)
    approve = serializers.BooleanField(default=False)


class NoteSerializer(VersionSerializer):
    note = serializers.CharField(max_length=2000, allow_blank=True, default="")


class CancelSerializer(VersionSerializer):
    scope = serializers.ChoiceField(choices=CANCEL_SCOPES)


class TaskFilterSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=TaskStatus.choices, required=False)
    type = serializers.ChoiceField(choices=TaskType.choices, required=False)
    priority = serializers.ChoiceField(choices=Priority.choices, required=False)
    plan_id = serializers.UUIDField(required=False)
    assignee = serializers.ChoiceField(choices=["me", "mavio"], required=False)
    attention = serializers.BooleanField(required=False)


class CalendarFilterSerializer(serializers.Serializer):
    def get_fields(self):
        # "from" is a Python keyword.
        return {
            "from": serializers.DateField(required=False, source="first"),
            "to": serializers.DateField(required=False, source="last"),
        }

    def validate(self, data):
        first, last = data.get("first"), data.get("last")
        if (first is None) != (last is None):
            raise serializers.ValidationError("Give both from and to, or neither.")
        if first and not timedelta(0) <= last - first < timedelta(days=MAX_CALENDAR_DAYS):
            raise serializers.ValidationError(
                f"`to` must not be before `from`, and at most {MAX_CALENDAR_DAYS} days apart."
            )
        return data


class TaskRefSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.SerializerMethodField()
    title = serializers.CharField()
    status = serializers.ChoiceField(choices=TaskStatus.choices)

    def get_number(self, task) -> str:
        return f"TSK-{task.number}"


class TaskPlanSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    week_number = serializers.IntegerField()
    status = serializers.CharField()


class AssigneeSerializer(serializers.Serializer):
    type = serializers.ChoiceField(choices=AssigneeType.choices)
    id = serializers.UUIDField(allow_null=True)
    name = serializers.CharField(allow_null=True)


class TaskSerializer(serializers.ModelSerializer):
    number = serializers.SerializerMethodField()
    status = serializers.ChoiceField(choices=TaskStatus.choices)
    assignee = serializers.SerializerMethodField()
    plan = TaskPlanSerializer(allow_null=True)
    depends_on = serializers.SerializerMethodField()
    approved = serializers.SerializerMethodField()
    approved_by = serializers.SerializerMethodField()
    cannot_run_reason = serializers.SerializerMethodField()
    overdue = serializers.SerializerMethodField()

    class Meta:
        model = Task
        fields = [
            "id",
            "number",
            "title",
            "description",
            "type",
            "priority",
            "status",
            "assignee",
            "channel",
            "expected_output",
            "pillar",
            "plan",
            "depends_on",
            "scheduled_at",
            "deadline_at",
            "requires_approval",
            "approved",
            "approved_by",
            "cannot_run_reason",
            "overdue",
            "result_note",
            "completed_at",
            "proposal_id",
            "version",
            "created_at",
            "updated_at",
        ]

    def get_number(self, task) -> str:
        return f"TSK-{task.number}"

    def get_assignee(self, task) -> AssigneeSerializer:
        user = task.assignee
        return {
            "type": task.assignee_type,
            "id": str(user.pk) if user else None,
            "name": user.full_name if user else None,
        }

    def get_depends_on(self, task) -> TaskRefSerializer(many=True):
        return TaskRefSerializer(
            [link.depends_on for link in task.dependencies.all()], many=True
        ).data

    def get_approved(self, task) -> bool:
        return task.approved_for is not None and task.approved_for == task.scheduled_at

    def get_approved_by(self, task) -> str | None:
        return task.approved_by_name or None

    def get_cannot_run_reason(self, task) -> str | None:
        return services.cannot_run(task)

    def get_overdue(self, task) -> bool:
        due = task.deadline_at or task.scheduled_at
        open_task = task.status not in (TaskStatus.COMPLETED, TaskStatus.CANCELLED)
        return bool(due and open_task and due < timezone.now())


class EventSerializer(serializers.Serializer):
    action = serializers.CharField()
    from_status = serializers.CharField(allow_blank=True)
    to_status = serializers.CharField()
    actor_name = serializers.CharField()
    created_at = serializers.DateTimeField()


class TaskRunStageSerializer(serializers.Serializer):
    name = serializers.CharField()
    label = serializers.CharField()
    status = serializers.CharField()


class TaskRunSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    status = serializers.CharField()
    error_code = serializers.CharField(allow_blank=True)
    retryable = serializers.BooleanField()
    stages = serializers.SerializerMethodField()
    started_at = serializers.DateTimeField(allow_null=True)
    finished_at = serializers.DateTimeField(allow_null=True)

    def get_stages(self, run) -> TaskRunStageSerializer(many=True):
        stages = sorted(run.stages.all(), key=lambda stage: stage.position)
        return TaskRunStageSerializer(stages, many=True).data


class TaskPostSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.SerializerMethodField()
    title = serializers.CharField()
    status = serializers.CharField()
    current_version = serializers.IntegerField()

    def get_number(self, content) -> str:
        return f"CNT-{content.number}"


class TaskDetailSerializer(TaskSerializer):
    run = serializers.SerializerMethodField(help_text="Mavio's latest run for this task.")
    posts = serializers.SerializerMethodField()
    history = serializers.SerializerMethodField()
    required_by = serializers.SerializerMethodField()

    class Meta(TaskSerializer.Meta):
        fields = [*TaskSerializer.Meta.fields, "required_by", "history", "run", "posts"]

    @extend_schema_field(TaskRunSerializer(allow_null=True))
    def get_run(self, task):
        run = content.task_run(task.product_id, task.pk)
        return TaskRunSerializer(run).data if run else None

    def get_posts(self, task) -> TaskPostSerializer(many=True):
        found = content.contents(task.product_id, task_id=task.pk)
        return TaskPostSerializer(found, many=True).data

    def get_history(self, task) -> EventSerializer(many=True):
        return EventSerializer(task.events.all(), many=True).data

    def get_required_by(self, task) -> TaskRefSerializer(many=True):
        return TaskRefSerializer(services.dependents_of(task), many=True).data


class CancelImpactSerializer(serializers.Serializer):
    scopes = serializers.ListField(child=serializers.ChoiceField(choices=CANCEL_SCOPES))
    blocked_by_cancelling = TaskRefSerializer(many=True)


class SummarySerializer(serializers.Serializer):
    total = serializers.IntegerField()
    completed = serializers.IntegerField()
    in_progress = serializers.IntegerField()
    needs_attention = serializers.IntegerField()
    assigned_to_mavio = serializers.IntegerField()
    assigned_to_me = serializers.IntegerField()


class CalendarPostSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.SerializerMethodField()
    title = serializers.CharField()
    scheduled_at = serializers.DateTimeField(source="approval.scheduled_at")
    task_id = serializers.UUIDField(allow_null=True)

    def get_number(self, content) -> str:
        return f"CNT-{content.number}"


class CalendarSerializer(serializers.Serializer):
    def get_fields(self):
        return {
            "from": serializers.DateField(),
            "to": serializers.DateField(),
            "timezone": serializers.CharField(),
            "tasks": TaskSerializer(many=True),
            "posts": CalendarPostSerializer(many=True),
            "unscheduled_count": serializers.IntegerField(),
            "unscheduled": TaskSerializer(many=True),
        }
