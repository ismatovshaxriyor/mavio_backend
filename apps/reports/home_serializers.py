"""The shapes of the two home screens."""

from rest_framework import serializers

from apps.agent.serializers import AgentSerializer, AgentStateSerializer, RunSerializer
from apps.core.metrics import MetricSerializer
from apps.reports.serializers import PerformanceOverviewSerializer, ProgressSerializer


class AttentionItemSerializer(serializers.Serializer):
    kind = serializers.CharField()
    product_id = serializers.UUIDField()
    id = serializers.UUIDField()
    label = serializers.CharField()
    at = serializers.DateTimeField(allow_null=True)
    reason = serializers.CharField(allow_null=True)


class AttentionSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    counts = serializers.DictField(child=serializers.IntegerField())
    items = AttentionItemSerializer(many=True)


class SetupStepSerializer(serializers.Serializer):
    step = serializers.ChoiceField(choices=["product", "intelligence", "telegram", "first_plan"])
    done = serializers.BooleanField()


class HomeRunSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    product_id = serializers.UUIDField()
    operation = serializers.CharField()
    title = serializers.CharField()
    status = serializers.CharField()
    error_code = serializers.CharField(allow_blank=True)
    created_at = serializers.DateTimeField()
    finished_at = serializers.DateTimeField(allow_null=True)


class HomePostSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    content_id = serializers.UUIDField()
    number = serializers.CharField()
    title = serializers.CharField()
    status = serializers.CharField()
    scheduled_at = serializers.DateTimeField(allow_null=True)
    published_at = serializers.DateTimeField(allow_null=True)


class HomeTaskSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    title = serializers.CharField()
    status = serializers.CharField()
    type = serializers.CharField()
    assignee_type = serializers.CharField()
    scheduled_at = serializers.DateTimeField(allow_null=True)


class HomePlanSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    week_number = serializers.IntegerField()
    week_start = serializers.DateField()
    status = serializers.CharField()
    tasks_total = serializers.IntegerField()
    tasks_completed = serializers.IntegerField()
    tasks = HomeTaskSerializer(many=True)


class HomeGoalFieldsSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    objective = serializers.CharField()
    objective_text = serializers.CharField(allow_blank=True)
    kpi = serializers.CharField()
    kpi_label = serializers.CharField(allow_blank=True)
    target = serializers.IntegerField()


class HomeGoalSerializer(HomeGoalFieldsSerializer):
    progress = ProgressSerializer()


class TelegramStateSerializer(serializers.Serializer):
    status = serializers.CharField()
    connected = serializers.BooleanField()
    channel_title = serializers.CharField(allow_null=True)
    channel_username = serializers.CharField(allow_null=True)
    failure_code = serializers.CharField(allow_null=True)


class HomeProductSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    status = serializers.CharField()
    onboarding_completed = serializers.BooleanField()
    missing = serializers.ListField(child=serializers.CharField())


class ProductHomeSerializer(serializers.Serializer):
    as_of = serializers.DateTimeField()
    product = HomeProductSerializer()
    setup = SetupStepSerializer(many=True)
    agent = AgentSerializer()
    telegram = TelegramStateSerializer()
    attention = AttentionSerializer()
    plan = HomePlanSerializer(allow_null=True)
    goal = HomeGoalSerializer(allow_null=True)
    results = PerformanceOverviewSerializer()
    upcoming = HomePostSerializer(many=True)
    recent_posts = HomePostSerializer(many=True)
    recent_runs = HomeRunSerializer(many=True)


class HomeTotalsSerializer(serializers.Serializer):
    products = serializers.IntegerField()
    active = serializers.IntegerField()
    archived = serializers.IntegerField()
    agents_paused = serializers.IntegerField()
    agents_working = serializers.IntegerField()
    pending_approvals = serializers.IntegerField()


class HomeUsageSerializer(serializers.Serializer):
    month = serializers.CharField()
    currency = serializers.CharField()
    scope = serializers.CharField()
    cost = serializers.DecimalField(max_digits=14, decimal_places=6)
    limit = serializers.DecimalField(max_digits=14, decimal_places=2, allow_null=True)
    remaining = serializers.DecimalField(max_digits=14, decimal_places=6, allow_null=True)


class HomeResultsSerializer(serializers.Serializer):
    published_posts = MetricSerializer()
    tracked_clicks = MetricSerializer()
    planned_tasks = MetricSerializer()
    completed_tasks = MetricSerializer()


class HomeRowSerializer(serializers.Serializer):
    product_id = serializers.UUIDField()
    name = serializers.CharField()
    domain = serializers.CharField(allow_blank=True)
    status = serializers.CharField()
    onboarding_completed = serializers.BooleanField()
    state = AgentStateSerializer()
    current_run = RunSerializer(allow_null=True)
    last_activity_at = serializers.DateTimeField(allow_null=True)
    pending_approvals = MetricSerializer()
    telegram_status = serializers.CharField()
    goal = HomeGoalFieldsSerializer(allow_null=True)
    results = HomeResultsSerializer()
    execution_problems = serializers.DictField(child=serializers.IntegerField())


class WorkspaceHomeSerializer(serializers.Serializer):
    as_of = serializers.DateTimeField()
    setup = SetupStepSerializer(many=True)
    totals = HomeTotalsSerializer()
    usage = HomeUsageSerializer()
    products = HomeRowSerializer(many=True)
    more_products = serializers.BooleanField()
    attention = AttentionSerializer()
    recent_runs = HomeRunSerializer(many=True)
