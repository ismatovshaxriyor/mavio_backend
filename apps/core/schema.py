from drf_spectacular.authentication import SessionScheme
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import serializers


class MavioSessionScheme(SessionScheme):
    target_class = "apps.core.authentication.SessionAuthentication"
    match_subclasses = True


class ErrorBodySerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    details = serializers.JSONField(allow_null=True)


class ErrorSerializer(serializers.Serializer):
    error = ErrorBodySerializer()


IDEMPOTENCY_KEY = OpenApiParameter(
    "Idempotency-Key",
    str,
    OpenApiParameter.HEADER,
    description="Repeating a request with the same key within 24 hours runs it only once.",
)


def endpoint(*, responses, errors=None, **kwargs):
    """extend_schema with error responses given as {status: "code, code"}."""
    documented = dict(responses)
    for code, names in (errors or {}).items():
        documented[code] = OpenApiResponse(ErrorSerializer, description=names)
    return extend_schema(responses=documented, **kwargs)
