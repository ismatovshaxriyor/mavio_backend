from rest_framework import generics

from apps.audit import selectors, serializers
from apps.core.schema import endpoint
from apps.workspaces.access import accessible_products, get_workspace_or_404, require


class AuditListView(generics.ListAPIView):
    serializer_class = serializers.AuditEventSerializer

    def get_queryset(self):
        membership = get_workspace_or_404(self.request.user, self.kwargs["workspace_id"]).membership
        require(membership, "audit.view")
        self.visible_products = (
            None
            if membership.all_products
            else {str(pk) for pk in accessible_products(membership).values_list("pk", flat=True)}
        )
        filters = serializers.AuditFilterSerializer(data=self.request.query_params)
        filters.is_valid(raise_exception=True)
        return selectors.events(membership, **filters.validated_data)

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "visible_products": self.visible_products}

    @endpoint(
        responses={200: serializers.AuditEventSerializer(many=True)},
        errors={
            400: "validation_error",
            401: "not_authenticated",
            403: "permission_denied, email_not_verified",
            404: "not_found",
        },
        parameters=[serializers.AuditFilterSerializer],
        tags=["audit"],
    )
    def get(self, request, workspace_id):
        return super().get(request)
