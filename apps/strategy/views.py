from django.http import Http404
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
from apps.strategy import plans, sections, selectors, serializers, services
from apps.strategy.models import SectionSuggestion

TAGS = ["strategy"]
_RUN_ERRORS = {
    "c429": "throttled",
    "c503": "ai_not_configured, service_unavailable",
}
_DETAIL = serializers.StrategyVersionDetailSerializer


def _version_or_404(product, version_id):
    return get_object_or_404(selectors.versions(product), pk=version_id)


def _version_response(request, product_id, version_id, **kwargs):
    product = product_for(request, product_id)
    return Response(_DETAIL(_version_or_404(product, version_id)).data, **kwargs)


class ReadinessView(APIView):
    @endpoint(
        responses={200: serializers.StrategyReadinessSerializer}, errors=READ_ERRORS, tags=TAGS
    )
    def get(self, request, product_id):
        product = product_for(request, product_id)
        data = selectors.readiness(product)
        return Response(serializers.StrategyReadinessSerializer(data).data)


class CurrentView(APIView):
    @endpoint(responses={200: serializers.StrategyCurrentSerializer}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id):
        data = selectors.current(product_for(request, product_id))
        return Response(serializers.StrategyCurrentSerializer(data).data)


class VersionListView(generics.ListAPIView):
    serializer_class = serializers.StrategyVersionSerializer

    def get_queryset(self):
        product = product_for(self.request, self.kwargs["product_id"])
        filters = validated(serializers.StrategyVersionFilterSerializer, self.request.query_params)
        return selectors.versions(product, **filters)

    @endpoint(
        responses={200: serializers.StrategyVersionSerializer(many=True)},
        errors={**READ_ERRORS, 400: "validation_error"},
        parameters=[serializers.StrategyVersionFilterSerializer],
        tags=TAGS,
    )
    def get(self, request, product_id):
        return super().get(request)

    @endpoint(
        request=serializers.ManualDraftSerializer,
        responses={201: _DETAIL},
        errors=write_errors(c409="idempotency_conflict"),
        parameters=[IDEMPOTENCY_KEY],
        tags=TAGS,
    )
    def post(self, request, product_id):
        product_for(request, product_id, "content.edit")

        def create():
            data = validated(serializers.ManualDraftSerializer, request.data)
            version = services.create_manual(request.user, product_id, **data)
            return _version_response(
                request, product_id, version.pk, status=status.HTTP_201_CREATED
            )

        return idempotent(request, create)


class GenerateView(APIView):
    @endpoint(
        request=serializers.StrategyConfigSerializer,
        responses={202: RunDetailSerializer},
        errors=write_errors(
            c409="strategy_not_ready, run_in_progress, agent_paused, idempotency_conflict",
            **_RUN_ERRORS,
        ),
        parameters=[IDEMPOTENCY_KEY],
        tags=TAGS,
    )
    def post(self, request, product_id):
        product = product_for(request, product_id, "content.edit")

        def create():
            config = dict(validated(serializers.StrategyConfigSerializer, request.data))
            config.setdefault("language", product.workspace.default_language)
            run = services.generate(request.user, product_id, config)
            run = run_for(request.user, run.pk)
            return Response(RunDetailSerializer(run).data, status=status.HTTP_202_ACCEPTED)

        return idempotent(request, create)


class CompareView(APIView):
    @endpoint(
        responses={200: serializers.StrategyComparisonSerializer}, errors=READ_ERRORS, tags=TAGS
    )
    def get(self, request, product_id, version_id, other_id):
        product = product_for(request, product_id)
        data = selectors.compare(
            _version_or_404(product, version_id), _version_or_404(product, other_id)
        )
        return Response(serializers.StrategyComparisonSerializer(data).data)


class VersionView(APIView):
    @endpoint(responses={200: _DETAIL}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id, version_id):
        return _version_response(request, product_id, version_id)


class CopyView(APIView):
    @endpoint(
        request=None,
        responses={201: _DETAIL},
        errors=write_errors(c409="idempotency_conflict"),
        parameters=[IDEMPOTENCY_KEY],
        tags=TAGS,
    )
    def post(self, request, product_id, version_id):
        product_for(request, product_id, "content.edit")

        def create():
            version = services.copy_version(request.user, product_id, version_id)
            return _version_response(
                request, product_id, version.pk, status=status.HTTP_201_CREATED
            )

        return idempotent(request, create)


class SectionView(APIView):
    @endpoint(
        request=serializers.SectionWriteSerializer,
        responses={200: _DETAIL},
        errors=write_errors(c409="version_conflict, version_not_editable"),
        tags=TAGS,
    )
    def put(self, request, product_id, version_id, section):
        product_for(request, product_id, "content.edit")
        if section not in sections.SECTIONS:
            raise Http404
        data = validated(serializers.SectionWriteSerializer, request.data)
        services.edit_section(request.user, product_id, version_id, section, **data)
        return _version_response(request, product_id, version_id)


class ReviseView(APIView):
    @endpoint(
        request=serializers.ReviseSerializer,
        responses={202: serializers.SuggestionSerializer},
        errors=write_errors(
            c409="version_not_editable, section_empty, run_in_progress, agent_paused, "
            "idempotency_conflict",
            **_RUN_ERRORS,
        ),
        parameters=[IDEMPOTENCY_KEY],
        tags=TAGS,
    )
    def post(self, request, product_id, version_id):
        product_for(request, product_id, "content.edit")

        def create():
            data = validated(serializers.ReviseSerializer, request.data)
            suggestion = services.request_revision(request.user, product_id, version_id, **data)
            suggestion.refresh_from_db()
            return Response(
                serializers.SuggestionSerializer(suggestion).data,
                status=status.HTTP_202_ACCEPTED,
            )

        return idempotent(request, create)


class SuggestionView(APIView):
    @endpoint(responses={200: serializers.SuggestionSerializer}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id, version_id, suggestion_id):
        product = product_for(request, product_id)
        suggestion = get_object_or_404(
            SectionSuggestion, pk=suggestion_id, version_id=version_id, product=product
        )
        return Response(serializers.SuggestionSerializer(suggestion).data)


class AcceptView(APIView):
    @endpoint(
        request=serializers.AcceptSerializer,
        responses={200: _DETAIL},
        errors=write_errors(c409="suggestion_not_ready, version_conflict, version_not_editable"),
        tags=TAGS,
    )
    def post(self, request, product_id, version_id, suggestion_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.AcceptSerializer, request.data)
        services.accept_suggestion(request.user, product_id, version_id, suggestion_id, **data)
        return _version_response(request, product_id, version_id)


class DiscardView(APIView):
    @endpoint(
        request=None,
        responses={200: serializers.SuggestionSerializer},
        errors=write_errors(c409="suggestion_not_ready"),
        tags=TAGS,
    )
    def post(self, request, product_id, version_id, suggestion_id):
        product_for(request, product_id, "content.edit")
        suggestion = services.discard_suggestion(
            request.user, product_id, version_id, suggestion_id
        )
        return Response(serializers.SuggestionSerializer(suggestion).data)


class ApproveView(APIView):
    @endpoint(
        request=serializers.StrategyApproveSerializer,
        responses={200: serializers.StrategyApprovedSerializer},
        errors=write_errors(c409="version_conflict, version_not_editable, strategy_incomplete"),
        tags=TAGS,
    )
    def post(self, request, product_id, version_id):
        product_for(request, product_id, "strategy.approve")
        data = validated(serializers.StrategyApproveSerializer, request.data)
        generate = data.pop("generate_week_01")
        services.approve(
            request.user, product_id, version_id, ip=client_ip_or_none(request), **data
        )
        product = product_for(request, product_id)
        version = _version_or_404(product, version_id)
        # Written out before the generation: whatever happens to the product or the user's
        # access meanwhile, the approval that was made is answered.
        data = serializers.StrategyApprovedSerializer(version).data
        if generate:
            week = plans.generate_first_week(request.user, product_id)
            data["week_generation"] = serializers.WeekGenerationSerializer(week).data
        return Response(data)


class RejectView(APIView):
    @endpoint(
        request=serializers.RejectSerializer,
        responses={200: _DETAIL},
        errors=write_errors(c409="version_not_editable"),
        tags=TAGS,
    )
    def post(self, request, product_id, version_id):
        product_for(request, product_id, "strategy.approve")
        data = validated(serializers.RejectSerializer, request.data)
        services.reject(request.user, product_id, version_id, ip=client_ip_or_none(request), **data)
        return _version_response(request, product_id, version_id)
