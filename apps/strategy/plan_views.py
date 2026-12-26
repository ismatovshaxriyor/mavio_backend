from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.agent.selectors import run_for
from apps.agent.serializers import RunDetailSerializer
from apps.core.client_ip import client_ip_or_none
from apps.core.idempotency import idempotent
from apps.core.schema import IDEMPOTENCY_KEY, endpoint
from apps.products.api import READ_ERRORS, product_for, validated, write_errors
from apps.strategy import plans, selectors, serializers
from apps.tasks import times

TAGS = ["weekly plans"]
_DETAIL = serializers.WeeklyPlanDetailSerializer
_APPROVE_409 = (
    "version_conflict, plan_not_editable, plan_incomplete, plan_week_passed, "
    "plan_times_passed, week_already_planned"
)


def _plan_response(request, product_id, plan_id, **kwargs):
    product = product_for(request, product_id)
    plan = get_object_or_404(selectors.plans(product), pk=plan_id)
    return Response(_DETAIL(plan, context={"today": times.today(product)}).data, **kwargs)


class PlanListView(generics.ListAPIView):
    serializer_class = serializers.WeeklyPlanSerializer

    def get_queryset(self):
        self.product = product_for(self.request, self.kwargs["product_id"])
        filters = validated(serializers.PlanFilterSerializer, self.request.query_params)
        return selectors.plans(self.product, **filters)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if hasattr(self, "product"):
            context["today"] = times.today(self.product)
        return context

    @endpoint(
        responses={200: serializers.WeeklyPlanSerializer(many=True)},
        errors={**READ_ERRORS, 400: "validation_error"},
        parameters=[serializers.PlanFilterSerializer],
        tags=TAGS,
    )
    def get(self, request, product_id):
        return super().get(request)

    @endpoint(
        request=serializers.PlanCreateSerializer,
        responses={201: _DETAIL},
        errors=write_errors(c409="strategy_not_active, strategy_period_over, idempotency_conflict"),
        parameters=[IDEMPOTENCY_KEY],
        tags=TAGS,
    )
    def post(self, request, product_id):
        product_for(request, product_id, "content.edit")

        def create():
            data = validated(serializers.PlanCreateSerializer, request.data)
            plan = plans.create_manual(request.user, product_id, **data)
            return _plan_response(request, product_id, plan.pk, status=status.HTTP_201_CREATED)

        return idempotent(request, create)


class PlanGenerateView(APIView):
    @endpoint(
        request=serializers.PlanConfigSerializer,
        responses={202: RunDetailSerializer},
        errors=write_errors(
            c409="strategy_not_active, strategy_period_over, run_in_progress, agent_paused, "
            "idempotency_conflict",
            c429="throttled",
            c503="ai_not_configured, service_unavailable",
        ),
        parameters=[IDEMPOTENCY_KEY],
        tags=TAGS,
    )
    def post(self, request, product_id):
        product_for(request, product_id, "content.edit")

        def create():
            config = dict(validated(serializers.PlanConfigSerializer, request.data))
            run = plans.generate(request.user, product_id, config)
            run = run_for(request.user, run.pk)
            return Response(RunDetailSerializer(run).data, status=status.HTTP_202_ACCEPTED)

        return idempotent(request, create)


class PlanView(APIView):
    @endpoint(responses={200: _DETAIL}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id, plan_id):
        return _plan_response(request, product_id, plan_id)

    @endpoint(
        request=serializers.PlanEditSerializer,
        responses={200: _DETAIL},
        errors=write_errors(c409="version_conflict, plan_not_editable"),
        tags=TAGS,
    )
    def put(self, request, product_id, plan_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.PlanEditSerializer, request.data)
        plans.edit(request.user, product_id, plan_id, **data)
        return _plan_response(request, product_id, plan_id)


class PlanApproveView(APIView):
    @endpoint(
        request=serializers.PlanApproveSerializer,
        responses={200: _DETAIL},
        errors=write_errors(c409=_APPROVE_409),
        tags=TAGS,
    )
    def post(self, request, product_id, plan_id):
        product_for(request, product_id, "strategy.approve")
        data = validated(serializers.PlanApproveSerializer, request.data)
        plans.approve(request.user, product_id, plan_id, ip=client_ip_or_none(request), **data)
        return _plan_response(request, product_id, plan_id)


class PlanRejectView(APIView):
    @endpoint(
        request=serializers.RejectSerializer,
        responses={200: _DETAIL},
        errors=write_errors(c409="plan_not_editable"),
        tags=TAGS,
    )
    def post(self, request, product_id, plan_id):
        product_for(request, product_id, "strategy.approve")
        data = validated(serializers.RejectSerializer, request.data)
        plans.reject(request.user, product_id, plan_id, ip=client_ip_or_none(request), **data)
        return _plan_response(request, product_id, plan_id)


class PlanPauseView(APIView):
    @endpoint(
        request=None,
        responses={200: _DETAIL},
        errors=write_errors(c409="plan_not_approved"),
        tags=TAGS,
    )
    def post(self, request, product_id, plan_id):
        product_for(request, product_id, "strategy.approve")
        plans.pause(request.user, product_id, plan_id, ip=client_ip_or_none(request))
        return _plan_response(request, product_id, plan_id)


class PlanResumeView(APIView):
    @endpoint(
        request=None,
        responses={200: _DETAIL},
        errors=write_errors(c409="plan_not_approved"),
        tags=TAGS,
    )
    def post(self, request, product_id, plan_id):
        product_for(request, product_id, "strategy.approve")
        plans.resume(request.user, product_id, plan_id, ip=client_ip_or_none(request))
        return _plan_response(request, product_id, plan_id)
