from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.audit.models import Action, ActorType, AuditEvent


class ActorSerializer(serializers.Serializer):
    id = serializers.UUIDField(allow_null=True)
    label = serializers.CharField()


class TargetSerializer(serializers.Serializer):
    type = serializers.CharField()
    id = serializers.CharField()
    label = serializers.CharField()


class AuditEventSerializer(serializers.ModelSerializer):
    actor = serializers.SerializerMethodField()
    target = serializers.SerializerMethodField()
    metadata = serializers.SerializerMethodField()
    product_id = serializers.UUIDField(allow_null=True)

    class Meta:
        model = AuditEvent
        fields = [
            "id",
            "actor_type",
            "actor",
            "action",
            "target",
            "summary",
            "metadata",
            "product_id",
            "created_at",
        ]

    @extend_schema_field(ActorSerializer)
    def get_actor(self, event):
        return ActorSerializer({"id": event.actor_id, "label": event.actor_label}).data

    @extend_schema_field(TargetSerializer)
    def get_target(self, event):
        target = {"type": event.target_type, "id": event.target_id, "label": event.target_label}
        return TargetSerializer(target).data

    @extend_schema_field(serializers.DictField())
    def get_metadata(self, event):
        visible = self.context["visible_products"]
        if visible is None or "product_ids" not in event.metadata:
            return event.metadata
        ids = [pk for pk in event.metadata["product_ids"] if pk in visible]
        return {**event.metadata, "product_ids": ids}


class AuditFilterSerializer(serializers.Serializer):
    actor_type = serializers.ChoiceField(choices=ActorType.choices, required=False)
    action = serializers.ChoiceField(choices=Action.choices, required=False)
    product = serializers.UUIDField(required=False)

    def get_fields(self):
        # "from" is a Python keyword, so these two cannot be class attributes.
        return {
            **super().get_fields(),
            "from": serializers.DateTimeField(required=False, source="start"),
            "to": serializers.DateTimeField(required=False, source="end"),
        }
