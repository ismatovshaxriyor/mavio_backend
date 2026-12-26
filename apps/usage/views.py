from rest_framework import generics
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.client_ip import client_ip_or_none
from apps.core.schema import endpoint
from apps.products.api import validated
from apps.usage import selectors, serializers, services
from apps.workspaces.access import get_workspace_or_404, require

READ_ERRORS = {401: "not_authenticated", 403: "email_not_verified", 404: "not_found"}


def _membership(request, workspace_id, permission="workspace.view"):
    membership = get_workspace_or_404(request.user, workspace_id).membership
    require(membership, permission)
    return membership


class UsageView(APIView):
    @endpoint(
        responses={200: serializers.UsageOverviewSerializer},
        errors={**READ_ERRORS, 400: "validation_error"},
        parameters=[serializers.MonthSerializer],
        tags=["usage"],
    )
    def get(self, request, workspace_id):
        membership = _membership(request, workspace_id)
        query = validated(serializers.MonthSerializer, request.query_params)
        data = selectors.overview(membership, **query)
        return Response(serializers.UsageOverviewSerializer(data).data)


class UsageProductsView(APIView):
    @endpoint(
        responses={200: serializers.UsageProductsSerializer},
        errors={**READ_ERRORS, 400: "validation_error"},
        parameters=[serializers.MonthSerializer],
        tags=["usage"],
    )
    def get(self, request, workspace_id):
        membership = _membership(request, workspace_id)
        query = validated(serializers.MonthSerializer, request.query_params)
        data = selectors.products(membership, **query)
        return Response(serializers.UsageProductsSerializer(data).data)


class UsageRecordListView(generics.ListAPIView):
    serializer_class = serializers.UsageRecordSerializer

    def get_queryset(self):
        membership = _membership(self.request, self.kwargs["workspace_id"])
        filters = validated(serializers.RecordFilterSerializer, self.request.query_params)
        return selectors.records(membership, **filters)

    @endpoint(
        responses={200: serializers.UsageRecordSerializer(many=True)},
        errors={**READ_ERRORS, 400: "validation_error"},
        parameters=[serializers.RecordFilterSerializer],
        tags=["usage"],
    )
    def get(self, request, workspace_id):
        return super().get(request)


def _budget_response(membership):
    return Response(serializers.BudgetSerializer(selectors.budget(membership)).data)


class BudgetView(APIView):
    @endpoint(responses={200: serializers.BudgetSerializer}, errors=READ_ERRORS, tags=["usage"])
    def get(self, request, workspace_id):
        return _budget_response(_membership(request, workspace_id))

    @endpoint(
        request=serializers.BudgetWriteSerializer,
        responses={200: serializers.BudgetSerializer},
        errors={
            400: "validation_error",
            401: "not_authenticated",
            403: "permission_denied, email_not_verified, csrf_failed",
            404: "not_found",
        },
        tags=["usage"],
    )
    def put(self, request, workspace_id):
        membership = _membership(request, workspace_id, "budget.manage")
        data = validated(serializers.BudgetWriteSerializer, request.data)
        services.set_budget(request.user, workspace_id, ip=client_ip_or_none(request), **data)
        return _budget_response(membership)


class BillingView(APIView):
    @endpoint(responses={200: serializers.BillingSerializer}, errors=READ_ERRORS, tags=["usage"])
    def get(self, request, workspace_id):
        data = selectors.billing(_membership(request, workspace_id))
        return Response(serializers.BillingSerializer(data).data)
