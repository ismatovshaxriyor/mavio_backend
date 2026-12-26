from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiResponse, OpenApiTypes, extend_schema
from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.chat.serializers import ProposalSerializer
from apps.core.client_ip import client_ip_or_none
from apps.core.idempotency import idempotent
from apps.core.pagination import CursorPagination
from apps.core.ratelimit import hit
from apps.core.schema import IDEMPOTENCY_KEY, endpoint
from apps.products.api import (
    READ_ERRORS,
    WRITE_ERRORS,
    product_for,
    validated,
    write_errors,
)
from apps.reports import (
    ai,
    export,
    figures,
    goals,
    home,
    home_serializers,
    periods,
    serializers,
    services,
    weekly,
)
from apps.reports.definitions import METRICS
from apps.reports.models import Goal, KpiEntry, Recommendation, WeeklyReport
from apps.workspaces.access import accessible_products, get_workspace_or_404

_GOAL = serializers.GoalProgressSerializer


class GoalListView(generics.ListAPIView):
    serializer_class = _GOAL

    def get_queryset(self):
        self.product = product_for(self.request, self.kwargs["product_id"])
        return Goal.objects.filter(product=self.product)

    def get_serializer(self, *args, **kwargs):
        serializer = super().get_serializer(*args, **kwargs)
        if args and isinstance(args[0], list):  # one set of queries for the whole page
            serializer.context["progress"] = goals.progress(self.product, args[0])
        return serializer

    @endpoint(responses={200: _GOAL(many=True)}, errors=READ_ERRORS, tags=["goals"])
    def get(self, request, product_id):
        return super().get(request)

    @endpoint(
        request=serializers.GoalWriteSerializer,
        responses={201: _GOAL},
        errors=write_errors(c409="goal_limit_reached"),
        tags=["goals"],
    )
    def post(self, request, product_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.GoalWriteSerializer, request.data)
        goal = services.create_goal(request.user, product_id, ip=client_ip_or_none(request), **data)
        return Response(_GOAL(goal).data, status=status.HTTP_201_CREATED)


class GoalDetailView(APIView):
    @endpoint(responses={200: _GOAL}, errors=READ_ERRORS, tags=["goals"])
    def get(self, request, product_id, goal_id):
        product = product_for(request, product_id)
        goal = get_object_or_404(Goal, pk=goal_id, product=product)
        return Response(_GOAL(goal).data)

    @endpoint(
        request=serializers.GoalWriteSerializer,
        responses={200: _GOAL},
        errors=WRITE_ERRORS,
        tags=["goals"],
    )
    def patch(self, request, product_id, goal_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.GoalWriteSerializer, request.data, partial=True)
        goal = services.update_goal(
            request.user, product_id, goal_id, ip=client_ip_or_none(request), **data
        )
        return Response(_GOAL(goal).data)

    @endpoint(request=None, responses={204: None}, errors=WRITE_ERRORS, tags=["goals"])
    def delete(self, request, product_id, goal_id):
        product_for(request, product_id, "content.edit")
        services.delete_goal(request.user, product_id, goal_id, ip=client_ip_or_none(request))
        return Response(status=status.HTTP_204_NO_CONTENT)


class EntryListView(APIView):
    @endpoint(
        responses={200: serializers.EntrySerializer(many=True)},
        errors=READ_ERRORS,
        tags=["goals"],
    )
    def get(self, request, product_id, goal_id):
        product = product_for(request, product_id)
        goal = get_object_or_404(Goal, pk=goal_id, product=product)
        found = KpiEntry.objects.filter(goal=goal)[: services.MAX_ENTRIES]
        return Response(serializers.EntrySerializer(found, many=True).data)

    @endpoint(
        request=serializers.EntryWriteSerializer,
        responses={201: serializers.EntrySerializer},
        errors=write_errors(c409="goal_not_manual, entry_limit_reached"),
        parameters=[IDEMPOTENCY_KEY],
        tags=["goals"],
    )
    def post(self, request, product_id, goal_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.EntryWriteSerializer, request.data)

        def add():
            entry = services.add_entry(
                request.user, product_id, goal_id, ip=client_ip_or_none(request), **data
            )
            body = serializers.EntrySerializer(entry).data
            return Response(body, status=status.HTTP_201_CREATED)

        return idempotent(request, add)


class EntryView(APIView):
    @endpoint(
        request=serializers.EntryWriteSerializer,
        responses={200: serializers.EntrySerializer},
        errors=write_errors(c409="goal_not_manual, entry_closed, entry_limit_reached"),
        tags=["goals"],
    )
    def patch(self, request, product_id, goal_id, entry_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.EntryWriteSerializer, request.data, partial=True)
        entry = services.correct_entry(
            request.user, product_id, goal_id, entry_id, ip=client_ip_or_none(request), **data
        )
        return Response(serializers.EntrySerializer(entry).data)

    @endpoint(
        request=None,
        responses={204: None},
        errors=write_errors(c409="goal_not_manual, entry_closed"),
        tags=["goals"],
    )
    def delete(self, request, product_id, goal_id, entry_id):
        product_for(request, product_id, "content.edit")
        services.remove_entry(
            request.user, product_id, goal_id, entry_id, ip=client_ip_or_none(request)
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


_TAGS = ["reports"]
_RANGE_ERRORS = {**READ_ERRORS, 400: "validation_error"}


def _asked(request, product, serializer):
    query = validated(serializer, request.query_params)
    span = periods.chosen(product, query.get("first"), query.get("last"))
    return span, query


class OverviewView(APIView):
    @endpoint(
        responses={200: serializers.PerformanceWithDefinitionsSerializer},
        errors=_RANGE_ERRORS,
        parameters=[serializers.ReportQuerySerializer],
        tags=_TAGS,
    )
    def get(self, request, product_id):
        product = product_for(request, product_id)
        span, query = _asked(request, product, serializers.ReportQuerySerializer)
        data = figures.overview(product, span, compared=query.get("compare", False))
        return Response({**data, "definitions": list(METRICS)})


class ContentReportView(APIView):
    @endpoint(
        responses={200: serializers.ContentReportSerializer},
        errors=_RANGE_ERRORS,
        parameters=[serializers.RangeSerializer],
        tags=_TAGS,
    )
    def get(self, request, product_id):
        product = product_for(request, product_id)
        span, _ = _asked(request, product, serializers.RangeSerializer)
        return Response(figures.content(product, span))


class ExecutionView(APIView):
    @endpoint(
        responses={200: serializers.ExecutionSerializer},
        errors=_RANGE_ERRORS,
        parameters=[serializers.RangeSerializer],
        tags=_TAGS,
    )
    def get(self, request, product_id):
        product = product_for(request, product_id)
        span, _ = _asked(request, product, serializers.RangeSerializer)
        return Response(figures.execution(product, span))


class NamePagination(CursorPagination):
    ordering = ("name", "id")


class PerformanceView(APIView):
    serializer_class = serializers.ProductResultSerializer
    pagination_class = NamePagination

    @endpoint(
        responses={200: serializers.ProductResultSerializer(many=True)},
        errors=_RANGE_ERRORS,
        parameters=[serializers.RangeSerializer],
        tags=_TAGS,
    )
    def get(self, request, workspace_id):
        workspace = get_workspace_or_404(request.user, workspace_id)
        query = validated(serializers.RangeSerializer, request.query_params)
        paginator = NamePagination()
        products = paginator.paginate_queryset(
            accessible_products(workspace.membership), request, view=self
        )
        rows = figures.workspace(products, query.get("first"), query.get("last"))
        return paginator.get_paginated_response(rows)


class WeekPagination(CursorPagination):
    ordering = ("-week_start", "-version", "-id")


def _report(request, product_id, report_id):
    product = product_for(request, product_id)
    return product, get_object_or_404(WeeklyReport, pk=report_id, product=product)


class WeeklyReportListView(APIView):
    serializer_class = serializers.WeeklyReportSerializer
    pagination_class = WeekPagination

    @endpoint(
        responses={200: serializers.WeeklyReportSerializer(many=True)},
        errors={**READ_ERRORS, 400: "validation_error"},
        parameters=[serializers.WeekFilterSerializer],
        tags=_TAGS,
    )
    def get(self, request, product_id):
        product = product_for(request, product_id)
        paginator = WeekPagination()
        page = paginator.paginate_queryset(
            WeeklyReport.objects.filter(
                product=product,
                **validated(serializers.WeekFilterSerializer, request.query_params),
            ),
            request,
            view=self,
        )
        data = serializers.WeeklyReportSerializer(page, many=True).data
        return paginator.get_paginated_response(data)

    @endpoint(
        request=serializers.WeeklyReportRequestSerializer,
        responses={201: serializers.WeeklyReportDetailSerializer},
        errors=write_errors(c409="report_limit_reached", c429="throttled"),
        parameters=[IDEMPOTENCY_KEY],
        tags=_TAGS,
    )
    def post(self, request, product_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.WeeklyReportRequestSerializer, request.data)

        def make():
            hit("weekly-report", str(request.user.pk), 30, 60 * 60)
            report = weekly.create(request.user, product_id, **data)
            body = serializers.WeeklyReportDetailSerializer(report).data
            return Response(body, status=status.HTTP_201_CREATED)

        return idempotent(request, make)


class WeeklyReportView(APIView):
    @endpoint(
        responses={200: serializers.WeeklyReportDetailSerializer},
        errors=READ_ERRORS,
        tags=_TAGS,
    )
    def get(self, request, product_id, report_id):
        _, report = _report(request, product_id, report_id)
        return Response(serializers.WeeklyReportDetailSerializer(report).data)


class ExportView(APIView):
    @extend_schema(
        responses={200: OpenApiResponse(OpenApiTypes.BINARY, description="text/csv")},
        parameters=[serializers.ExportSerializer],
        tags=_TAGS,
    )
    def get(self, request, product_id, report_id):
        product, report = _report(request, product_id, report_id)
        query = validated(serializers.ExportSerializer, request.query_params)
        delimiter = ";" if query["separator"] == "semicolon" else ","
        response = HttpResponse(
            export.csv_of(report, product, delimiter=delimiter, language=request.user.lang_id),
            content_type="text/csv; charset=utf-8",
        )
        name = f"weekly-report-{report.week_start}-v{report.version}.csv"
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        response["X-Content-Type-Options"] = "nosniff"
        return response


class InsightsView(APIView):
    @endpoint(
        request=None,
        responses={202: serializers.WeeklyReportDetailSerializer},
        errors=write_errors(
            c402="ai_budget_exceeded",
            c409="nothing_to_report, agent_paused, run_in_progress",
            c429="throttled",
            c503="ai_not_configured, service_unavailable",
        ),
        tags=_TAGS,
    )
    def post(self, request, product_id, report_id):
        _report(request, product_id, report_id)
        product_for(request, product_id, "content.edit")
        ai.request(request.user, product_id, report_id)
        _, report = _report(request, product_id, report_id)
        body = serializers.WeeklyReportDetailSerializer(report).data
        return Response(body, status=status.HTTP_202_ACCEPTED)


class RecommendationPagination(CursorPagination):
    ordering = ("-created_at", "-id")


class RecommendationListView(APIView):
    serializer_class = serializers.RecommendationSerializer
    pagination_class = RecommendationPagination

    @endpoint(
        responses={200: serializers.RecommendationSerializer(many=True)},
        errors={**READ_ERRORS, 400: "validation_error"},
        parameters=[serializers.RecommendationFilterSerializer],
        tags=_TAGS,
    )
    def get(self, request, product_id):
        product = product_for(request, product_id)
        query = validated(serializers.RecommendationFilterSerializer, request.query_params)
        found = Recommendation.objects.filter(product=product, **query)
        found = found.select_related("summary__report").prefetch_related("cards")
        paginator = RecommendationPagination()
        page = paginator.paginate_queryset(found, request, view=self)
        data = serializers.RecommendationSerializer(page, many=True).data
        return paginator.get_paginated_response(data)


def _recommendation(request, recommendation_id):
    item = ai.recommendation(request.user, recommendation_id)
    return Response(serializers.RecommendationSerializer(item).data)


class TakeView(APIView):
    @endpoint(
        request=None,
        responses={200: ProposalSerializer},
        errors=write_errors(c409="recommendation_dismissed, recommendation_not_applicable"),
        tags=_TAGS,
    )
    def post(self, request, recommendation_id):
        card = ai.take(request.user, recommendation_id)
        product = ai.recommendation(request.user, recommendation_id).product
        return Response(ProposalSerializer(card, context={"product": product}).data)


class DismissRecommendationView(APIView):
    @endpoint(
        request=None,
        responses={200: serializers.RecommendationSerializer},
        errors=write_errors(c409="recommendation_taken"),
        tags=_TAGS,
    )
    def post(self, request, recommendation_id):
        ai.dismiss(request.user, recommendation_id)
        return _recommendation(request, recommendation_id)


class ProductHomeView(APIView):
    @endpoint(
        responses={200: home_serializers.ProductHomeSerializer}, errors=READ_ERRORS, tags=_TAGS
    )
    def get(self, request, product_id):
        data = home.product_home(product_for(request, product_id))
        return Response(home_serializers.ProductHomeSerializer(data).data)


class WorkspaceHomeView(APIView):
    @endpoint(
        responses={200: home_serializers.WorkspaceHomeSerializer}, errors=READ_ERRORS, tags=_TAGS
    )
    def get(self, request, workspace_id):
        membership = get_workspace_or_404(request.user, workspace_id).membership
        data = home.workspace_home(membership)
        return Response(home_serializers.WorkspaceHomeSerializer(data).data)
