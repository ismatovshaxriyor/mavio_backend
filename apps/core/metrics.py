"""The one shape of a number that is reported. What is unknown has no value: never 0."""

from rest_framework import serializers

STATUSES = ["measured", "manual", "unavailable", "not_configured"]


class MetricSerializer(serializers.Serializer):
    value = serializers.JSONField(allow_null=True)
    status = serializers.ChoiceField(choices=STATUSES)
    source = serializers.CharField(allow_null=True)
    reason = serializers.CharField(allow_null=True)


def measured(value: int, source: str) -> dict:
    return {"value": value, "status": "measured", "source": source, "reason": None}


def unavailable(reason: str, source: str | None = None) -> dict:
    return {"value": None, "status": "unavailable", "source": source, "reason": reason}


def not_configured(reason: str) -> dict:
    return {"value": None, "status": "not_configured", "source": None, "reason": reason}
