from urllib.parse import urlsplit

from rest_framework import serializers

from apps.agent.models import RunStatus
from apps.core.validators import validate_timezone
from apps.products.models import BusinessModel, Onboarding, OnboardingMode, Product, ProductStatus


class WebURLField(serializers.CharField):
    """An http or https address without credentials."""

    def __init__(self, **kwargs):
        super().__init__(**{"max_length": 500, **kwargs})

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        if not value:
            return value
        try:
            parts = urlsplit(value)
            valid = (
                parts.scheme.lower() in ("http", "https")
                and parts.hostname
                and "@" not in parts.netloc
                and (parts.port or 1)
                and not any(character.isspace() for character in value)
            )
        except ValueError:
            valid = False
        if not valid:
            raise serializers.ValidationError("Enter an http or https address.")
        return value


class ProductWriteSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=150)
    website_url = WebURLField(required=False, allow_blank=True)
    description = serializers.CharField(max_length=2000, required=False, allow_blank=True)
    category = serializers.CharField(max_length=100, required=False, allow_blank=True)
    business_model = serializers.ChoiceField(
        choices=BusinessModel.choices, required=False, allow_blank=True
    )
    target_market = serializers.CharField(max_length=200, required=False, allow_blank=True)
    timezone = serializers.CharField(max_length=64, required=False, validators=[validate_timezone])


class ProductSerializer(serializers.ModelSerializer):
    workspace_id = serializers.UUIDField()
    icon_url = serializers.SerializerMethodField()
    onboarding_completed = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = [
            "id",
            "workspace_id",
            "name",
            "website_url",
            "domain",
            "description",
            "category",
            "business_model",
            "target_market",
            "timezone",
            "icon_url",
            "status",
            "archived_at",
            "onboarding_completed",
            "created_at",
            "updated_at",
        ]

    def get_icon_url(self, product) -> str | None:
        if not product.icon:
            return None
        # The version changes with the file, so a cached old icon is not shown.
        version = product.icon.rsplit("/", 1)[-1][:8]
        return f"/api/v1/products/{product.pk}/icon?v={version}"

    def get_onboarding_completed(self, product) -> bool:
        return product.onboarding.completed_at is not None


class ProductFilterSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=ProductStatus.choices, required=False)
    q = serializers.CharField(max_length=150, required=False, allow_blank=True)


class DeleteProductSerializer(serializers.Serializer):
    confirm_name = serializers.CharField(max_length=150, trim_whitespace=False)


class IconSerializer(serializers.Serializer):
    file = serializers.FileField()


class OnboardingWriteSerializer(serializers.Serializer):
    mode = serializers.ChoiceField(choices=OnboardingMode.choices, required=False)
    current_step = serializers.IntegerField(min_value=1, max_value=7, required=False)


class OnboardingStepSerializer(serializers.Serializer):
    step = serializers.IntegerField()
    met = serializers.BooleanField()
    missing = serializers.ListField(child=serializers.CharField())


class OnboardingAnalysisSerializer(serializers.Serializer):
    run_id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=RunStatus.choices)


class OnboardingSerializer(serializers.ModelSerializer):
    steps = OnboardingStepSerializer(many=True)
    analysis = OnboardingAnalysisSerializer(allow_null=True, help_text="The latest analysis run.")

    class Meta:
        model = Onboarding
        fields = ["mode", "current_step", "completed_at", "steps", "analysis"]
