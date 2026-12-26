from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.schema import endpoint
from apps.notifications import selectors, serializers, services
from apps.workspaces.access import get_workspace_or_404

READ_ERRORS = {401: "not_authenticated", 403: "email_not_verified", 404: "not_found"}
WRITE_ERRORS = {
    401: "not_authenticated",
    403: "email_not_verified, csrf_failed",
    404: "not_found",
}


def _membership(request, workspace_id):
    return get_workspace_or_404(request.user, workspace_id).membership


class NotificationListView(generics.ListAPIView):
    serializer_class = serializers.NotificationSerializer

    def get_queryset(self):
        membership = _membership(self.request, self.kwargs["workspace_id"])
        filters = serializers.NotificationFilterSerializer(data=self.request.query_params)
        filters.is_valid(raise_exception=True)
        data = filters.validated_data
        queryset = selectors.inbox(membership)
        if "product" in data:
            queryset = queryset.filter(product_id=data["product"])
        if "category" in data:
            queryset = queryset.filter(category=data["category"])
        if data.get("unread") is not None:
            queryset = queryset.filter(read_at__isnull=data["unread"])
        return queryset

    @endpoint(
        responses={200: serializers.NotificationSerializer(many=True)},
        errors={**READ_ERRORS, 400: "validation_error"},
        parameters=[serializers.NotificationFilterSerializer],
        tags=["notifications"],
    )
    def get(self, request, workspace_id):
        return super().get(request)


class UnreadCountView(APIView):
    @endpoint(
        responses={200: serializers.UnreadCountSerializer},
        errors=READ_ERRORS,
        tags=["notifications"],
    )
    def get(self, request, workspace_id):
        inbox = selectors.inbox(_membership(request, workspace_id))
        return Response({"unread": inbox.filter(read_at=None).count()})


class MarkReadView(APIView):
    @endpoint(
        request=None,
        responses={204: None},
        errors=WRITE_ERRORS,
        tags=["notifications"],
    )
    def post(self, request, workspace_id, notification_id):
        inbox = selectors.inbox(_membership(request, workspace_id))
        notification = generics.get_object_or_404(inbox, pk=notification_id)
        services.mark_read(inbox.filter(pk=notification.pk))
        return Response(status=status.HTTP_204_NO_CONTENT)


class MarkAllReadView(APIView):
    @endpoint(
        request=None,
        responses={200: serializers.MarkedSerializer},
        errors=WRITE_ERRORS,
        tags=["notifications"],
    )
    def post(self, request, workspace_id):
        inbox = selectors.inbox(_membership(request, workspace_id))
        return Response({"marked": services.mark_read(inbox)})


class PreferencesView(APIView):
    @endpoint(
        responses={200: serializers.PreferencesSerializer},
        errors=READ_ERRORS,
        tags=["notifications"],
    )
    def get(self, request, workspace_id):
        membership = _membership(request, workspace_id)
        return Response({"preferences": selectors.preferences(membership)})

    @endpoint(
        request=serializers.PreferencesSerializer,
        responses={200: serializers.PreferencesSerializer},
        errors={**WRITE_ERRORS, 400: "validation_error, category_always_on"},
        tags=["notifications"],
    )
    def put(self, request, workspace_id):
        membership = _membership(request, workspace_id)
        serializer = serializers.PreferencesSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.set_preferences(membership, serializer.validated_data["preferences"])
        return Response({"preferences": selectors.preferences(membership)})
