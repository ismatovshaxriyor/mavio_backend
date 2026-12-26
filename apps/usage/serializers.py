from datetime import date
from decimal import Decimal

from rest_framework import serializers

from apps.ai.models import Alias
from apps.usage.models import Operation, UsageRecord, UsageStatus


def _cost(**kwargs):
    return serializers.DecimalField(max_digits=16, decimal_places=6, **kwargs)


def _limit(**kwargs):
    return serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal(0),
        max_value=Decimal(1_000_000),
        **kwargs,
    )


class MonthSerializer(serializers.Serializer):
    month = serializers.RegexField(r"^20\d\d-(0[1-9]|1[0-2])$", required=False, help_text="YYYY-MM")

    def validate_month(self, value):
        year, month = value.split("-")
        return date(int(year), int(month), 1)


class TokensSerializer(serializers.Serializer):
    input = serializers.IntegerField()
    cache_read = serializers.IntegerField()
    cache_write = serializers.IntegerField()
    output = serializers.IntegerField()
    image = serializers.IntegerField(help_text="Output tokens of pictures.")


class ProductUsageSerializer(serializers.Serializer):
    product_id = serializers.UUIDField(allow_null=True)
    name = serializers.CharField(allow_null=True)
    deleted = serializers.BooleanField()
    cost = _cost()
    tokens = TokensSerializer()


class OperationUsageSerializer(serializers.Serializer):
    operation = serializers.ChoiceField(choices=Operation.choices)
    cost = _cost()
    calls = serializers.IntegerField()


class UsageOverviewSerializer(serializers.Serializer):
    month = serializers.CharField()
    period_start = serializers.DateTimeField()
    period_end = serializers.DateTimeField()
    scope = serializers.ChoiceField(choices=["workspace", "products"])
    currency = serializers.CharField()
    cost = _cost()
    reserved = _cost()
    limit = _limit(allow_null=True)
    remaining = _cost(allow_null=True)
    tokens = TokensSerializer()
    by_product = ProductUsageSerializer(many=True)
    by_operation = OperationUsageSerializer(many=True)


class ProductUsageWithCapSerializer(ProductUsageSerializer):
    monthly_limit = _limit(allow_null=True)


class UsageProductsSerializer(serializers.Serializer):
    month = serializers.CharField()
    currency = serializers.CharField()
    results = ProductUsageWithCapSerializer(many=True)


class UsageRecordSerializer(serializers.ModelSerializer):
    product_id = serializers.UUIDField(allow_null=True)
    product_name = serializers.SerializerMethodField()
    model = serializers.ChoiceField(source="alias", choices=Alias.choices)
    run_id = serializers.SerializerMethodField()
    cost = _cost()
    status = serializers.ChoiceField(choices=UsageStatus.choices)

    class Meta:
        model = UsageRecord
        fields = [
            "id",
            "created_at",
            "operation",
            "product_id",
            "product_name",
            "model",
            "input_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "output_tokens",
            "image_tokens",
            "images",
            "cost",
            "status",
            "run_id",
        ]

    def get_product_name(self, record) -> str | None:
        return record.product_name or None

    def get_run_id(self, record) -> str | None:
        return record.run_ref or None


class RecordFilterSerializer(serializers.Serializer):
    product = serializers.UUIDField(required=False)
    operation = serializers.ChoiceField(choices=Operation.choices, required=False)
    model = serializers.ChoiceField(choices=Alias.choices, required=False)

    def get_fields(self):
        # "from" is a Python keyword, so these two cannot be class attributes.
        return {
            **super().get_fields(),
            "from": serializers.DateTimeField(required=False, source="start"),
            "to": serializers.DateTimeField(required=False, source="end"),
        }


class ProductLimitSerializer(serializers.Serializer):
    product_id = serializers.UUIDField()
    monthly_limit = _limit(allow_null=True)


class BudgetWriteSerializer(serializers.Serializer):
    monthly_limit = _limit()
    product_limits = ProductLimitSerializer(many=True, allow_empty=True, max_length=500)


class ProductCapSerializer(serializers.Serializer):
    product_id = serializers.UUIDField()
    name = serializers.CharField()
    monthly_limit = _limit(allow_null=True)


class BudgetSerializer(serializers.Serializer):
    currency = serializers.CharField()
    monthly_limit = _limit(allow_null=True)
    product_limits = ProductCapSerializer(many=True)
    warning_thresholds = serializers.ListField(child=serializers.IntegerField())
    period_end = serializers.DateTimeField()


class PlanSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()
    status = serializers.CharField()


class BillingBudgetSerializer(serializers.Serializer):
    currency = serializers.CharField()
    limit = _limit(allow_null=True)
    spent = _cost(allow_null=True)


class BillingSerializer(serializers.Serializer):
    plan = PlanSerializer()
    period_start = serializers.DateTimeField()
    period_end = serializers.DateTimeField()
    product_count = serializers.IntegerField()
    ai_budget = BillingBudgetSerializer()
    invoices = serializers.ListField(child=serializers.JSONField(), help_text="Always empty.")
