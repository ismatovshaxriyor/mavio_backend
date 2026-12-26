from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.core.choices import Language
from apps.strategy import sections, selectors
from apps.strategy import sections as section_types
from apps.strategy.models import Author, SectionSuggestion, SuggestionStatus, VersionStatus


class StrategyConfigSerializer(serializers.Serializer):
    """Screen 36. It guides one draft and changes nothing in the knowledge base."""

    goal_id = serializers.UUIDField(required=False, help_text="Absent: the primary goal.")
    audience_id = serializers.UUIDField(
        required=False, help_text="A confirmed segment. Absent: the primary one."
    )
    channel = serializers.ChoiceField(choices=["telegram"], default="telegram")
    duration_days = serializers.IntegerField(min_value=7, max_value=180, default=30)
    starts_on = serializers.DateField(
        required=False, help_text="Absent: today in the product's time zone."
    )
    posts_per_week = serializers.IntegerField(min_value=1, max_value=14, default=3)
    language = serializers.ChoiceField(choices=Language.choices, required=False)
    brand_restrictions = serializers.CharField(max_length=1000, allow_blank=True, default="")
    instructions = serializers.CharField(max_length=2000, allow_blank=True, default="")

    def to_internal_value(self, data):
        values = super().to_internal_value(data)
        # What is stored is JSON.
        for name in ("goal_id", "audience_id"):
            if name in values:
                values[name] = str(values[name])
        return values


class ManualDraftSerializer(serializers.Serializer):
    starts_on = serializers.DateField(required=False)
    duration_days = serializers.IntegerField(min_value=7, max_value=180, default=30)


class SectionWriteSerializer(serializers.Serializer):
    revision = serializers.IntegerField(min_value=1)
    content = serializers.JSONField(help_text="The whole section, in the shape of `sections`.")


class ReviseSerializer(serializers.Serializer):
    section = serializers.ChoiceField(choices=[n for n in sections.SECTIONS if n != "period"])
    instructions = serializers.CharField(max_length=1000)
    content = serializers.JSONField(
        required=False, help_text="The section as it is on screen, if it has unsaved changes."
    )


class AcceptSerializer(serializers.Serializer):
    revision = serializers.IntegerField(min_value=1)


class ApproveSerializer(serializers.Serializer):
    number = serializers.CharField(max_length=20)
    content_hash = serializers.CharField(max_length=64)


class RejectSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500, allow_blank=True, default="")


class StrategyVersionFilterSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=VersionStatus.choices, required=False)


class StrategyVersionRefSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()


class StrategyVersionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=VersionStatus.choices)
    title = serializers.SerializerMethodField()
    starts_on = serializers.SerializerMethodField()
    ends_on = serializers.SerializerMethodField()
    author = serializers.ChoiceField(choices=Author.choices)
    author_name = serializers.CharField(source="created_by_name")
    based_on = StrategyVersionRefSerializer(allow_null=True)
    change_summary = serializers.CharField()
    complete = serializers.BooleanField()
    revision = serializers.IntegerField()
    content_hash = serializers.SerializerMethodField()
    run_id = serializers.UUIDField(allow_null=True)
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()
    approved_at = serializers.DateTimeField(allow_null=True)
    approved_by = serializers.SerializerMethodField()
    rejected_at = serializers.DateTimeField(allow_null=True)
    rejected_by = serializers.SerializerMethodField()
    rejection_reason = serializers.CharField(allow_blank=True)

    def get_title(self, version) -> str | None:
        return (version.content.get("direction") or {}).get("title")

    def get_starts_on(self, version) -> str | None:
        return (version.content.get("period") or {}).get("starts_on")

    def get_ends_on(self, version) -> str | None:
        return (version.content.get("period") or {}).get("ends_on")

    def get_content_hash(self, version) -> str:
        return sections.content_hash(version.number, version.content)

    def get_approved_by(self, version) -> str | None:
        return version.approved_by_name or None

    def get_rejected_by(self, version) -> str | None:
        return version.rejected_by_name or None


class SuggestionSerializer(serializers.ModelSerializer):
    version_id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=SuggestionStatus.choices)
    base = serializers.JSONField()
    content = serializers.JSONField(allow_null=True)

    class Meta:
        model = SectionSuggestion
        fields = [
            "id",
            "version_id",
            "section",
            "instructions",
            "status",
            "base",
            "content",
            "run_id",
            "created_at",
        ]


class StrategyVersionDetailSerializer(StrategyVersionSerializer):
    config = serializers.JSONField(help_text="What was asked of the generation; {} by hand.")
    sections = serializers.SerializerMethodField()
    missing_sections = serializers.SerializerMethodField()
    open_suggestions = serializers.SerializerMethodField()

    @extend_schema_field(section_types.openapi_schema())
    def get_sections(self, version):
        return {name: version.content.get(name) for name in sections.SECTIONS}

    def get_missing_sections(self, version) -> list[str]:
        return sections.missing(version.content)

    @extend_schema_field(SuggestionSerializer(many=True))
    def get_open_suggestions(self, version):
        return SuggestionSerializer(selectors.open_suggestions(version), many=True).data


class StrategyGenerationSerializer(serializers.Serializer):
    run_id = serializers.UUIDField()
    status = serializers.CharField(help_text="A run status.")
    version_id = serializers.UUIDField(allow_null=True)


class StrategyCurrentSerializer(serializers.Serializer):
    active = StrategyVersionDetailSerializer(allow_null=True)
    draft = StrategyVersionSerializer(allow_null=True)
    generation = StrategyGenerationSerializer(allow_null=True)


class StrategyReadinessItemSerializer(serializers.Serializer):
    key = serializers.CharField()
    required = serializers.BooleanField()
    status = serializers.ChoiceField(choices=["ready", "missing", "unavailable"])
    detail = serializers.JSONField(allow_null=True)


class StrategyReadinessSerializer(serializers.Serializer):
    ready = serializers.BooleanField()
    items = StrategyReadinessItemSerializer(many=True)


class StrategyChangeSerializer(serializers.Serializer):
    section = serializers.CharField()
    label = serializers.CharField()
    before = serializers.JSONField(allow_null=True)
    after = serializers.JSONField(allow_null=True)


class StrategyComparisonSerializer(serializers.Serializer):
    def get_fields(self):
        return {
            "from": StrategyVersionSerializer(),
            "to": StrategyVersionSerializer(),
            "changes": StrategyChangeSerializer(many=True),
            "impact": serializers.CharField(),
        }
