from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.core.metrics import MetricSerializer
from apps.publishing.models import Publication, PublicationAttempt, PublicationStatus
from apps.tracking import selectors as tracking


class AttemptSerializer(serializers.ModelSerializer):
    class Meta:
        model = PublicationAttempt
        fields = ["number", "started_at", "finished_at", "outcome", "http_status"]


class FailureSerializer(serializers.Serializer):
    code = serializers.CharField()
    detail = serializers.CharField(allow_null=True, help_text="Telegram's words, if it refused.")


class PublicationSerializer(serializers.ModelSerializer):
    content_id = serializers.UUIDField()
    number = serializers.IntegerField(source="content.number")
    version = serializers.IntegerField(source="version.number")
    title = serializers.CharField(source="version.title")
    channel_id = serializers.CharField()
    approved_by_name = serializers.CharField(source="approval.approved_by_name")
    failure = serializers.SerializerMethodField()
    message_id = serializers.IntegerField(allow_null=True)
    url = serializers.SerializerMethodField()
    settled_by_name = serializers.SerializerMethodField()

    class Meta:
        model = Publication
        fields = [
            "id",
            "content_id",
            "number",
            "version",
            "title",
            "status",
            "channel_id",
            "approved_by_name",
            "scheduled_at",
            "next_attempt_at",
            "published_at",
            "message_id",
            "url",
            "failure",
            "settled_at",
            "settled_by_name",
        ]

    @extend_schema_field(FailureSerializer(allow_null=True))
    def get_failure(self, publication):
        if not publication.failure_code:
            return None
        return {"code": publication.failure_code, "detail": publication.failure_detail or None}

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_url(self, publication):
        return publication.url or None

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_settled_by_name(self, publication):
        return publication.settled_by_name or None


class PublicationDetailSerializer(PublicationSerializer):
    attempts = serializers.SerializerMethodField()
    clicks = serializers.SerializerMethodField()

    class Meta(PublicationSerializer.Meta):
        fields = [*PublicationSerializer.Meta.fields, "attempts", "clicks"]

    @extend_schema_field(MetricSerializer)
    def get_clicks(self, publication):
        return tracking.publication_clicks(publication)

    @extend_schema_field(AttemptSerializer(many=True))
    def get_attempts(self, publication):
        return AttemptSerializer(publication.attempts.order_by("number"), many=True).data


class PublicationFilterSerializer(serializers.Serializer):
    status = serializers.ChoiceField(PublicationStatus.values, required=False)
    content = serializers.UUIDField(required=False)


class PublishSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)


class MarkPublishedSerializer(serializers.Serializer):
    message_id = serializers.IntegerField(
        min_value=1, max_value=2**53, required=False, allow_null=True
    )


class ResumePreviewSerializer(serializers.Serializer):
    items = PublicationSerializer(many=True)
