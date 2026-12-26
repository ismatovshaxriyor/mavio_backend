from django.http import StreamingHttpResponse
from drf_spectacular.utils import OpenApiParameter, OpenApiTypes
from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.agent import controls, selectors, serializers, services, stream
from apps.agent.models import ACTIVE_STATUSES, Trigger
from apps.agent.pipelines import analyze_product
from apps.core.client_ip import client_ip_or_none
from apps.core.errors import APIError
from apps.core.idempotency import idempotent
from apps.core.schema import IDEMPOTENCY_KEY, endpoint
from apps.products.api import READ_ERRORS, WRITE_ERRORS, product_for, validated, write_errors
from apps.workspaces.access import get_workspace_or_404, require

FILTER_ERRORS = {**READ_ERRORS, 400: "validation_error"}
START_ERRORS = write_errors(
    c409="run_in_progress, agent_paused, nothing_to_analyze, source_not_ready, "
    "idempotency_conflict",
    c429="throttled",
    c503="ai_not_configured, service_unavailable",
)


def _agent_response(product):
    return Response(serializers.AgentSerializer(selectors.overview(product)).data)


def _run_response(user, run_id, **kwargs):
    run = selectors.run_for(user, run_id)
    return Response(serializers.RunDetailSerializer(run).data, **kwargs)


class AgentView(APIView):
    @endpoint(responses={200: serializers.AgentSerializer}, errors=READ_ERRORS, tags=["agent"])
    def get(self, request, product_id):
        return _agent_response(product_for(request, product_id))


class _StateView(APIView):
    change = None

    def post(self, request, product_id):
        product_for(request, product_id, "agent.pause")
        self.change(request.user, product_id, ip=client_ip_or_none(request))
        return _agent_response(product_for(request, product_id))


_STATE_SCHEMA = {
    "request": None,
    "responses": {200: serializers.AgentSerializer},
    "errors": WRITE_ERRORS,
    "tags": ["agent"],
}


class PauseView(_StateView):
    change = staticmethod(services.pause)

    @endpoint(**_STATE_SCHEMA)
    def post(self, request, product_id):
        return super().post(request, product_id)


class ResumeView(_StateView):
    change = staticmethod(services.resume)

    @endpoint(**_STATE_SCHEMA)
    def post(self, request, product_id):
        return super().post(request, product_id)


class ControlsView(APIView):
    @endpoint(responses={200: serializers.ControlsSerializer}, errors=READ_ERRORS, tags=["agent"])
    def get(self, request, product_id):
        product_for(request, product_id)
        data = {
            "autonomy": controls.AUTONOMY,
            "allowed": controls.ALLOWED,
            "approval_required": controls.APPROVAL_REQUIRED,
            "restricted": controls.RESTRICTED,
        }
        return Response(serializers.ControlsSerializer(data).data)


def _preferences_response(product):
    return Response(serializers.AgentPreferencesSerializer(selectors.preferences(product)).data)


class PreferencesView(APIView):
    @endpoint(
        responses={200: serializers.AgentPreferencesSerializer}, errors=READ_ERRORS, tags=["agent"]
    )
    def get(self, request, product_id):
        return _preferences_response(product_for(request, product_id))

    @endpoint(
        request=serializers.AgentPreferencesWriteSerializer,
        responses={200: serializers.AgentPreferencesSerializer},
        errors=WRITE_ERRORS,
        tags=["agent"],
    )
    def put(self, request, product_id):
        product_for(request, product_id, "product.manage")
        data = validated(serializers.AgentPreferencesWriteSerializer, request.data)
        services.set_preferences(request.user, product_id, **data)
        return _preferences_response(product_for(request, product_id))


class AnalysisView(APIView):
    @endpoint(
        request=serializers.AnalysisSerializer,
        responses={202: serializers.RunDetailSerializer},
        errors=START_ERRORS,
        parameters=[IDEMPOTENCY_KEY],
        tags=["runs"],
    )
    def post(self, request, product_id):
        product = product_for(request, product_id, "content.edit")

        def create():
            data = validated(serializers.AnalysisSerializer, request.data)
            source_id = data.get("source_id")
            if source_id:
                trigger = Trigger.KNOWLEDGE_BASE
            elif product.onboarding.completed_at is None:
                trigger = Trigger.ONBOARDING
            else:
                trigger = Trigger.MANUAL
            run = services.start(
                request.user,
                product_id,
                analyze_product.NAME,
                input={"source_id": str(source_id) if source_id else None},
                trigger=trigger,
            )
            return _run_response(request.user, run.pk, status=status.HTTP_202_ACCEPTED)

        return idempotent(request, create)


class RunListView(generics.ListAPIView):
    serializer_class = serializers.RunSerializer

    def get_queryset(self):
        product = product_for(self.request, self.kwargs["product_id"])
        filters = validated(serializers.RunFilterSerializer, self.request.query_params)
        return selectors.runs(product, **filters)

    @endpoint(
        responses={200: serializers.RunSerializer(many=True)},
        errors=FILTER_ERRORS,
        parameters=[serializers.RunFilterSerializer],
        tags=["runs"],
    )
    def get(self, request, product_id):
        return super().get(request)


class RunDetailView(APIView):
    @endpoint(responses={200: serializers.RunDetailSerializer}, errors=READ_ERRORS, tags=["runs"])
    def get(self, request, run_id):
        return _run_response(request.user, run_id)


def _writable_run(request, run_id):
    run = selectors.run_for(request.user, run_id)
    require(run.product.membership, "content.edit")
    return run


class RunCancelView(APIView):
    @endpoint(
        request=None,
        responses={200: serializers.RunDetailSerializer},
        errors=write_errors(c409="run_finished"),
        tags=["runs"],
    )
    def post(self, request, run_id):
        run = _writable_run(request, run_id)
        services.cancel(request.user, run.product_id, run.pk)
        return _run_response(request.user, run_id)


class RunRetryView(APIView):
    @endpoint(
        request=None,
        responses={202: serializers.RunDetailSerializer},
        errors=write_errors(
            c409="run_not_retryable, run_in_progress, agent_paused",
            c429="throttled",
            c503="ai_not_configured, service_unavailable",
        ),
        tags=["runs"],
    )
    def post(self, request, run_id):
        run = _writable_run(request, run_id)
        services.retry(request.user, run.product_id, run.pk)
        return _run_response(request.user, run_id, status=status.HTTP_202_ACCEPTED)


def _last_event_id(request) -> int:
    value = request.headers.get("Last-Event-ID") or request.query_params.get("last_event_id")
    if not value:
        return 0
    if not (value.isascii() and value.isdigit() and len(value) <= 9):
        raise APIError("validation_error", "Invalid last event id.")
    return int(value)


class RunEventsView(APIView):
    def perform_content_negotiation(self, request, force=False):
        # EventSource asks for text/event-stream; errors are still answered in JSON.
        renderer = self.get_renderers()[0]
        return renderer, renderer.media_type

    @endpoint(
        responses={(200, "text/event-stream"): OpenApiTypes.STR, 204: None},
        errors={**FILTER_ERRORS, 429: "throttled", 503: "service_unavailable"},
        parameters=[
            OpenApiParameter("Last-Event-ID", int, OpenApiParameter.HEADER),
            OpenApiParameter("last_event_id", int, OpenApiParameter.QUERY),
        ],
        tags=["runs"],
    )
    def get(self, request, run_id):
        run = selectors.run_for(request.user, run_id)
        after = _last_event_id(request)
        if run.status not in ACTIVE_STATUSES and after >= run.last_sequence:
            # Tells EventSource to stop reconnecting.
            return Response(status=status.HTTP_204_NO_CONTENT)
        slot = stream.acquire(request.user.pk)
        response = StreamingHttpResponse(
            stream.events(run.pk, request.user, request.session.session_key, after, slot),
            content_type="text/event-stream",
        )
        response["Cache-Control"] = "no-cache, no-transform"
        # nginx and proxies like it would otherwise hold the events back.
        response["X-Accel-Buffering"] = "no"
        stream.close_connection()
        return response


class ActivityView(APIView):
    @endpoint(responses={200: serializers.ActivitySerializer}, errors=READ_ERRORS, tags=["agent"])
    def get(self, request, workspace_id):
        membership = get_workspace_or_404(request.user, workspace_id).membership
        data = {"results": selectors.activity(membership)}
        return Response(serializers.ActivitySerializer(data).data)
