from rest_framework import serializers

from apps.core.errors import APIError
from apps.notifications.models import ALWAYS_ON, Category, Notification


class NotificationSerializer(serializers.ModelSerializer):
    product_id = serializers.UUIDField(allow_null=True)

    class Meta:
        model = Notification
        fields = [
            "id",
            "category",
            "title",
            "body",
            "product_id",
            "target_type",
            "target_id",
            "read_at",
            "created_at",
        ]


class NotificationFilterSerializer(serializers.Serializer):
    product = serializers.UUIDField(required=False)
    category = serializers.ChoiceField(choices=Category.choices, required=False)
    unread = serializers.BooleanField(required=False, default=None, allow_null=True)


class UnreadCountSerializer(serializers.Serializer):
    unread = serializers.IntegerField()


class MarkedSerializer(serializers.Serializer):
    marked = serializers.IntegerField()


class PreferenceSerializer(serializers.Serializer):
    category = serializers.ChoiceField(choices=Category.choices)
    enabled = serializers.BooleanField()
    locked = serializers.BooleanField(read_only=True)


class PreferencesSerializer(serializers.Serializer):
    preferences = PreferenceSerializer(many=True)

    def validate_preferences(self, items):
        refused = sorted(
            item["category"]
            for item in items
            if item["category"] in ALWAYS_ON and not item["enabled"]
        )
        if refused:
            raise APIError(
                "category_always_on",
                "These notifications cannot be turned off.",
                details={"categories": refused},
            )
        return items
