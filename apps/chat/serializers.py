from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.agent.lifecycle import error_of
from apps.agent.serializers import ErrorInfoSerializer
from apps.chat import reading
from apps.chat.models import Conversation, Message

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


class MessageSerializer(serializers.ModelSerializer):
    run_id = serializers.UUIDField(allow_null=True)
    references = AttachedSerializer(many=True)
    sources = AnswerSourceSerializer(many=True)
    steps = StepSerializer(many=True)
    missing = serializers.ListField(child=serializers.CharField())
    error = serializers.SerializerMethodField()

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
            "created_at",
        ]

    @extend_schema_field(ErrorInfoSerializer(allow_null=True))
    def get_error(self, message):
        return error_of(message.error_code)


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
