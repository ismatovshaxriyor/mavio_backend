from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.intelligence import selectors, sync
from apps.intelligence.models import (
    Audience,
    AudienceKind,
    BrandGuideline,
    Competitor,
    ConflictStatus,
    Fact,
    FactConflict,
    FactKey,
    KnowledgeSource,
    Resolution,
    ReviewStatus,
    SourceStatus,
    SourceType,
    Tone,
)
from apps.intelligence.services import MAX_NOTE
from apps.intelligence.values import has_bare_amount
from apps.products.serializers import WebURLField
from apps.reports.serializers import GoalSerializer


@extend_schema_field(
    {"oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]}
)
class FactValueField(serializers.JSONField):
    """Text, or a list of strings for key_features; the service checks which."""


def _terms(max_items, max_length, **kwargs):
    child = serializers.CharField(max_length=max_length)
    return serializers.ListField(child=child, max_length=max_items, required=False, **kwargs)


class SourceSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()
    file = serializers.SerializerMethodField()
    error = serializers.SerializerMethodField()
    fact_count = serializers.SerializerMethodField()

    class Meta:
        model = KnowledgeSource
        fields = [
            "id",
            "type",
            "label",
            "url",
            "file",
            "status",
            "error",
            "fact_count",
            "last_synced_at",
            "created_at",
            "updated_at",
        ]

    def get_fact_count(self, source) -> int:
        # The list annotates it; a single source is counted here.
        count = getattr(source, "fact_count", None)
        return source.facts.count() if count is None else count

    def get_url(self, source) -> str | None:
        return source.url or None

    @extend_schema_field(
        {
            "type": "object",
            "nullable": True,
            "properties": {"name": {"type": "string"}, "size": {"type": "integer"}},
        }
    )
    def get_file(self, source):
        if source.type != SourceType.DOCUMENT:
            return None
        return {"name": source.file_name, "size": source.file_size}

    @extend_schema_field(
        {
            "type": "object",
            "nullable": True,
            "properties": {"code": {"type": "string"}, "message": {"type": "string"}},
        }
    )
    def get_error(self, source):
        if not source.error_code:
            return None
        return {"code": source.error_code, "message": sync.MESSAGES[source.error_code]}


class SourcePageSerializer(serializers.Serializer):
    url = serializers.CharField()
    status = serializers.ChoiceField(choices=["ok", "failed"])
    http_status = serializers.IntegerField(allow_null=True)
    error_code = serializers.CharField(allow_null=True)


class FactSerializer(serializers.ModelSerializer):
    value = FactValueField()
    source = serializers.SerializerMethodField()
    confirmed_by = serializers.CharField(
        source="confirmed_by.full_name", default=None, allow_null=True
    )
    has_open_conflict = serializers.SerializerMethodField()
    check_amounts = serializers.SerializerMethodField(
        help_text="An unconfirmed price with an amount under a thousand and no unit."
    )

    class Meta:
        model = Fact
        fields = [
            "id",
            "key",
            "label",
            "value",
            "origin",
            "status",
            "source",
            "evidence_url",
            "evidence_quote",
            "confirmed_by",
            "confirmed_at",
            "has_open_conflict",
            "check_amounts",
            "version",
            "created_at",
            "updated_at",
        ]

    @extend_schema_field(
        {
            "type": "object",
            "nullable": True,
            "properties": {
                "id": {"type": "string", "format": "uuid"},
                "label": {"type": "string"},
                "status": {"type": "string"},
            },
        }
    )
    def get_source(self, fact):
        source = fact.source
        if source is None:
            return None
        return {"id": str(source.pk), "label": source.label, "status": source.status}

    def get_check_amounts(self, fact) -> bool:
        return (
            fact.key == FactKey.PRICING
            and fact.status != ReviewStatus.CONFIRMED
            and has_bare_amount(str(fact.value))
        )

    def get_has_open_conflict(self, fact) -> bool:
        return fact.has_open_conflict


class RemovalSerializer(serializers.Serializer):
    facts_removed = serializers.IntegerField()
    facts_kept = serializers.IntegerField()
    conflicts_removed = serializers.IntegerField()


class SourceDetailSerializer(SourceSerializer):
    pages = SourcePageSerializer(many=True)
    text = serializers.SerializerMethodField()
    excerpt = serializers.SerializerMethodField()
    text_length = serializers.SerializerMethodField()
    facts = serializers.SerializerMethodField()
    removal = serializers.SerializerMethodField()

    class Meta(SourceSerializer.Meta):
        fields = [
            *SourceSerializer.Meta.fields,
            "pages",
            "text",
            "excerpt",
            "text_length",
            "facts",
            "removal",
        ]

    def get_text(self, source) -> str | None:
        """The whole text of a note, which its author edits; null for other types."""
        return source.text if source.type == SourceType.NOTE else None

    def get_excerpt(self, source) -> str:
        return source.text[: selectors.EXCERPT]

    def get_text_length(self, source) -> int:
        return len(source.text)

    @extend_schema_field(FactSerializer(many=True))
    def get_facts(self, source):
        rows = selectors.facts(source.product_id).filter(source=source).order_by("created_at")
        return FactSerializer(rows, many=True).data

    @extend_schema_field(RemovalSerializer)
    def get_removal(self, source):
        return selectors.removal_impact(source)


class SourceCreateSerializer(serializers.Serializer):
    type = serializers.ChoiceField(choices=SourceType.choices)
    label = serializers.CharField(max_length=200, required=False, allow_blank=True)
    url = serializers.CharField(max_length=2000, required=False)
    text = serializers.CharField(max_length=MAX_NOTE, required=False)
    file = serializers.FileField(required=False, help_text="Documents only, as multipart.")

    def validate(self, data):
        needed = {"website": "url", "page": "url", "note": "text", "document": "file"}
        field = needed[data["type"]]
        if field not in data:
            raise serializers.ValidationError({field: ["This field is required."]})
        extra = {"url", "text", "file"} - {field}
        if present := sorted(extra & data.keys()):
            message = f"Not used for a {data['type']} source."
            raise serializers.ValidationError({name: [message] for name in present})
        return data


class SourceUpdateSerializer(serializers.Serializer):
    label = serializers.CharField(max_length=200, required=False)
    text = serializers.CharField(max_length=MAX_NOTE, required=False)


class SourceFilterSerializer(serializers.Serializer):
    type = serializers.ChoiceField(choices=SourceType.choices, required=False)
    status = serializers.ChoiceField(choices=SourceStatus.choices, required=False)
    q = serializers.CharField(max_length=200, required=False, allow_blank=True)


class FactCreateSerializer(serializers.Serializer):
    key = serializers.ChoiceField(choices=FactKey.choices)
    label = serializers.CharField(max_length=120, required=False, allow_blank=True)
    value = FactValueField()


class FactUpdateSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    label = serializers.CharField(max_length=120, required=False)
    value = FactValueField(required=False)


class FactConfirmSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)


class FactFilterSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=ReviewStatus.choices, required=False)
    key = serializers.ChoiceField(choices=FactKey.choices, required=False)


class ConflictSerializer(serializers.ModelSerializer):
    fact = serializers.SerializerMethodField()
    detected_value = FactValueField()
    source = serializers.SerializerMethodField()
    resolved_by = serializers.CharField(
        source="resolved_by.full_name", default=None, allow_null=True
    )

    class Meta:
        model = FactConflict
        fields = [
            "id",
            "fact",
            "detected_value",
            "origin",
            "source",
            "evidence_url",
            "evidence_quote",
            "detected_at",
            "status",
            "resolution",
            "resolved_by",
            "resolved_at",
        ]

    @extend_schema_field(
        {
            "type": "object",
            "properties": {
                "id": {"type": "string", "format": "uuid"},
                "key": {"type": "string"},
                "label": {"type": "string"},
                "value": {
                    "oneOf": [
                        {"type": "string"},
                        {"type": "array", "items": {"type": "string"}},
                    ]
                },
                "version": {"type": "integer"},
                "confirmed_by": {"type": "string", "nullable": True},
                "confirmed_at": {"type": "string", "format": "date-time", "nullable": True},
            },
        }
    )
    def get_fact(self, conflict):
        fact = conflict.fact
        return {
            "id": str(fact.pk),
            "key": fact.key,
            "label": fact.label,
            "value": fact.value,
            "version": fact.version,
            "confirmed_by": fact.confirmed_by.full_name if fact.confirmed_by else None,
            "confirmed_at": serializers.DateTimeField().to_representation(fact.confirmed_at)
            if fact.confirmed_at
            else None,
        }

    @extend_schema_field(
        {
            "type": "object",
            "nullable": True,
            "properties": {
                "id": {"type": "string", "format": "uuid"},
                "label": {"type": "string"},
            },
        }
    )
    def get_source(self, conflict):
        source = conflict.source
        return {"id": str(source.pk), "label": source.label} if source else None


class ConflictResolveSerializer(serializers.Serializer):
    resolution = serializers.ChoiceField(choices=Resolution.choices)
    version = serializers.IntegerField(min_value=1, required=False)


class ConflictFilterSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=ConflictStatus.choices, required=False)


class AudienceSerializer(serializers.ModelSerializer):
    pain_points = serializers.ListField(child=serializers.CharField())
    desired_outcomes = serializers.ListField(child=serializers.CharField())
    buying_triggers = serializers.ListField(child=serializers.CharField())

    class Meta:
        model = Audience
        fields = [
            "id",
            "kind",
            "name",
            "pain_points",
            "desired_outcomes",
            "buying_triggers",
            "origin",
            "status",
            "created_at",
            "updated_at",
        ]


class AudienceWriteSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=AudienceKind.choices)
    name = serializers.CharField(max_length=200)
    pain_points = _terms(20, 300)
    desired_outcomes = _terms(20, 300)
    buying_triggers = _terms(20, 300)


class CompetitorSerializer(serializers.ModelSerializer):
    class Meta:
        model = Competitor
        fields = [
            "id",
            "name",
            "url",
            "notes",
            "difference",
            "origin",
            "created_at",
            "updated_at",
        ]


class CompetitorWriteSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=150)
    url = WebURLField(required=False, allow_blank=True)
    notes = serializers.CharField(max_length=2000, required=False, allow_blank=True)
    difference = serializers.CharField(max_length=2000, required=False, allow_blank=True)


class BrandSerializer(serializers.ModelSerializer):
    preferred_terms = serializers.ListField(child=serializers.CharField())
    avoided_terms = serializers.ListField(child=serializers.CharField())

    class Meta:
        model = BrandGuideline
        fields = ["tone", "preferred_terms", "avoided_terms"]


class BrandWriteSerializer(serializers.Serializer):
    tone = serializers.ChoiceField(choices=Tone.choices)
    preferred_terms = _terms(50, 80, default=list)
    avoided_terms = _terms(50, 80, default=list)


class ChecklistItemSerializer(serializers.Serializer):
    key = serializers.CharField()
    state = serializers.ChoiceField(choices=["confirmed", "needs_review", "outdated", "missing"])


class ChecklistSerializer(serializers.Serializer):
    completed = serializers.IntegerField()
    total = serializers.IntegerField()
    items = ChecklistItemSerializer(many=True)


class CountsSerializer(serializers.Serializer):
    sources = serializers.IntegerField()
    sources_by_status = serializers.DictField(child=serializers.IntegerField())
    facts_confirmed = serializers.IntegerField()
    facts_needs_review = serializers.IntegerField()
    open_conflicts = serializers.IntegerField()
    audiences = serializers.IntegerField()
    competitors = serializers.IntegerField()


class OverviewSerializer(serializers.Serializer):
    key_facts = FactSerializer(many=True)
    primary_goal = GoalSerializer(allow_null=True)
    tone = serializers.CharField(allow_blank=True)
    counts = CountsSerializer()
    checklist = ChecklistSerializer()
