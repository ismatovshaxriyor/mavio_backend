from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.agent.lifecycle import error_of
from apps.agent.serializers import ErrorInfoSerializer
from apps.chat import proposals, reading
from apps.chat.models import (
    Conversation,
    Message,
    Proposal,
    ProposalKind,
    ProposalStatus,
)

MAX_TEXT = 4000
MAX_REFERENCES = 5


class ConversationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Conversation
        fields = ["id", "title", "last_message_at", "created_at"]


class RenameSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=120)


class ReferenceSerializer(serializers.Serializer):
    type = serializers.ChoiceField(choices=reading.REFERENCES)
    id = serializers.UUIDField()


class AttachedSerializer(ReferenceSerializer):
    label = serializers.CharField()


class SendSerializer(serializers.Serializer):
    text = serializers.CharField(max_length=MAX_TEXT)
    references = ReferenceSerializer(many=True, required=False, max_length=MAX_REFERENCES)


class AnswerSourceSerializer(serializers.Serializer):
    type = serializers.CharField()
    id = serializers.UUIDField(allow_null=True)
    label = serializers.CharField()


class StepSerializer(serializers.Serializer):
    label = serializers.CharField()
    status = serializers.ChoiceField(choices=["done", "failed"])


class CreatedSerializer(serializers.Serializer):
    type = serializers.CharField()
    id = serializers.UUIDField(allow_null=True)
    label = serializers.CharField()
    run_id = serializers.UUIDField(allow_null=True)


class ProposalSerializer(serializers.ModelSerializer):
    """`context["product"]` is needed: what a card says beside its fields is read now."""

    kind = serializers.ChoiceField(choices=ProposalKind.choices)
    status = serializers.ChoiceField(choices=ProposalStatus.choices)
    fields_ = serializers.JSONField(source="data")
    about = serializers.SerializerMethodField()
    stale = serializers.SerializerMethodField()
    starts_ai = serializers.SerializerMethodField()
    result = CreatedSerializer(allow_null=True)

    class Meta:
        model = Proposal
        fields = [
            "id",
            "kind",
            "status",
            "fields_",
            "about",
            "stale",
            "starts_ai",
            "result",
            "created_at",
            "decided_at",
        ]

    def get_fields(self):
        fields = super().get_fields()
        # "fields" is taken by the serializer itself.
        return {("fields" if name == "fields_" else name): f for name, f in fields.items()}

    def get_about(self, card) -> dict:
        if card.status != ProposalStatus.OPEN:
            return {}
        return proposals.about(self.context["product"], card)

    def get_stale(self, card) -> bool:
        open_ = card.status == ProposalStatus.OPEN
        return open_ and proposals.is_stale(self.context["product"], card)

    def get_starts_ai(self, card) -> bool:
        return card.kind in proposals.STARTS_AI


class ConfirmSerializer(serializers.Serializer):
    def get_fields(self):
        return {"fields": serializers.DictField(required=False, default=dict)}


class MessageSerializer(serializers.ModelSerializer):
    run_id = serializers.UUIDField(allow_null=True)
    references = AttachedSerializer(many=True)
    sources = AnswerSourceSerializer(many=True)
    steps = StepSerializer(many=True)
    missing = serializers.ListField(child=serializers.CharField())
    error = serializers.SerializerMethodField()
    proposals = ProposalSerializer(many=True)

    class Meta:
        model = Message
        fields = [
            "id",
            "number",
            "role",
            "text",
            "status",
            "run_id",
            "references",
            "sources",
            "steps",
            "missing",
            "error",
            "proposals",
            "created_at",
        ]

    @extend_schema_field(ErrorInfoSerializer(allow_null=True))
    def get_error(self, message):
        error = error_of(message.error_code)
        if error:
            # An answer that was overtaken can no longer be retried.
            error["retryable"] = bool(message.run and message.run.retryable)
        return error


class SentSerializer(serializers.Serializer):
    run_id = serializers.UUIDField()
    message = MessageSerializer()
    reply = MessageSerializer()


class SearchSerializer(serializers.Serializer):
    q = serializers.CharField(max_length=100, required=False, allow_blank=True)
    type = serializers.ChoiceField(choices=reading.REFERENCES, required=False)


class HistorySearchSerializer(serializers.Serializer):
    q = serializers.CharField(max_length=100, required=False, allow_blank=True)


class FoundSerializer(serializers.Serializer):
    type = serializers.ChoiceField(choices=reading.REFERENCES)
    id = serializers.UUIDField()
    label = serializers.CharField()
    detail = serializers.CharField()


class SearchResultsSerializer(serializers.Serializer):
    results = FoundSerializer(many=True)
