"""Project URLs plus views that provoke each kind of API error."""

from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.urls import path
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle

from apps.core.errors import APIError
from config.urls import handler404, handler500  # noqa: F401
from config.urls import urlpatterns as project_urlpatterns

SECRET = "sk-test-abcdefghijklmnop"


class ItemSerializer(serializers.Serializer):
    name = serializers.CharField()
    count = serializers.IntegerField()


class OncePerMinute(SimpleRateThrottle):
    rate = "1/min"

    def get_cache_key(self, request, view):
        return f"once:{self.get_ident(request)}"


@api_view(["POST"])
@permission_classes([AllowAny])
def validate(request):
    ItemSerializer(data=request.data).is_valid(raise_exception=True)
    return Response({})


@api_view(["GET", "POST"])
def private(request):
    return Response({"ok": True})


@api_view(["GET"])
@permission_classes([AllowAny])
def forbidden(request):
    raise PermissionDenied("internal reason")


@api_view(["GET"])
@permission_classes([AllowAny])
def missing(request):
    raise Http404("No Product matches the given query.")


@api_view(["GET"])
@permission_classes([AllowAny])
def domain_error(request):
    raise APIError("version_conflict", "The item changed.", 409, {"version": 3})


@api_view(["GET"])
@permission_classes([AllowAny])
@throttle_classes([OncePerMinute])
def throttled(request):
    return Response({})


@api_view(["GET"])
@permission_classes([AllowAny])
def boom(request):
    raise RuntimeError(f"database password hunter2 and key {SECRET}")


urlpatterns = [
    path("api/v1/test/validate", validate),
    path("api/v1/test/private", private),
    path("api/v1/test/forbidden", forbidden),
    path("api/v1/test/missing", missing),
    path("api/v1/test/domain", domain_error),
    path("api/v1/test/throttled", throttled),
    path("api/v1/test/boom", boom),
    *project_urlpatterns,
]
