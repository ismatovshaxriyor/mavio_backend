from rest_framework import serializers

from apps.integrations.models import ConnectionStatus
from apps.integrations.selectors import KINDS

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
STATUSES = ("not_connected", *ConnectionStatus.values)


class BotSerializer(serializers.Serializer):
    name = serializers.CharField()
    username = serializers.CharField()
    token_hint = serializers.CharField(
        allow_null=True, help_text="Last 4 characters; only for owners and admins."
    )


class ChannelSerializer(serializers.Serializer):
    id = serializers.CharField(help_text="The id Telegram returned, as a string.")
    title = serializers.CharField()
    username = serializers.CharField(allow_null=True)


class TelegramPreferencesSerializer(serializers.Serializer):
    days = serializers.ListField(child=serializers.ChoiceField(DAYS), max_length=7)
    window_from = serializers.TimeField(allow_null=True)
    window_to = serializers.TimeField(allow_null=True)

    def validate(self, data):
        if (data["window_from"] is None) != (data["window_to"] is None):
            raise serializers.ValidationError({"window_to": ["Give both times or neither."]})
        if data["window_from"] and data["window_from"] >= data["window_to"]:
            raise serializers.ValidationError({"window_to": ["Must be after the start."]})
        data["days"] = [day for day in DAYS if day in data["days"]]
        return data


class TelegramSerializer(serializers.Serializer):
    status = serializers.ChoiceField(STATUSES)
    failure_code = serializers.CharField(allow_null=True)
    bot = BotSerializer(allow_null=True)
    channel = ChannelSerializer(allow_null=True)
    verified_at = serializers.DateTimeField(allow_null=True)
    checked_at = serializers.DateTimeField(allow_null=True)
    last_published_at = serializers.DateTimeField(allow_null=True)
    scheduled_count = serializers.IntegerField()
    sending_enabled = serializers.BooleanField()
    preferences = TelegramPreferencesSerializer()


class BotTokenSerializer(serializers.Serializer):
    token = serializers.CharField(write_only=True, max_length=120, style={"input_type": "password"})


class ChannelInputSerializer(serializers.Serializer):
    channel = serializers.CharField(max_length=64, help_text="@username or -100… id")
    end_approvals = serializers.BooleanField(default=False)


class DisconnectSerializer(serializers.Serializer):
    confirm = serializers.CharField(max_length=200, help_text="The product name.")


class TestPostSerializer(serializers.Serializer):
    outcome = serializers.ChoiceField(("sent", "refused", "not_sent", "uncertain"))
    message_id = serializers.IntegerField(allow_null=True)


class ActivityFilterSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(tuple(KINDS), required=False)
