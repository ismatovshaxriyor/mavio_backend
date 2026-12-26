from datetime import timedelta

from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.content import services as content
from apps.core.client_ip import client_ip_or_none
from apps.core.idempotency import idempotent
from apps.core.schema import IDEMPOTENCY_KEY, endpoint
from apps.products.api import READ_ERRORS, product_for, validated, write_errors
from apps.tasks import selectors, serializers, services, times

TAGS = ["tasks"]
_DETAIL = serializers.TaskDetailSerializer
_ACTION_409 = "version_conflict, transition_not_allowed, task_closed"


def _task_response(request, product_id, task_id, **kwargs):
    product = product_for(request, product_id)
    task = get_object_or_404(selectors.tasks(product), pk=task_id)
    return Response(_DETAIL(task).data, **kwargs)


class TaskListView(generics.ListAPIView):
    serializer_class = serializers.TaskSerializer

    def get_queryset(self):
        product = product_for(self.request, self.kwargs["product_id"])
        filters = validated(serializers.TaskFilterSerializer, self.request.query_params)
        return selectors.filtered(product, self.request.user, **filters)

    @endpoint(
        responses={200: serializers.TaskSerializer(many=True)},
        errors={**READ_ERRORS, 400: "validation_error"},
        parameters=[serializers.TaskFilterSerializer],
        tags=TAGS,
    )
    def get(self, request, product_id):
        return super().get(request)

    @endpoint(
        request=serializers.TaskCreateSerializer,
        responses={201: _DETAIL},
        errors=write_errors(c409="task_limit_reached, dependency_cycle, idempotency_conflict"),
        parameters=[IDEMPOTENCY_KEY],
        tags=TAGS,
    )
    def post(self, request, product_id):
        product_for(request, product_id, "content.edit")

        def create():
            data = validated(serializers.TaskCreateSerializer, request.data)
            task = services.create(request.user, product_id, ip=client_ip_or_none(request), **data)
            return _task_response(request, product_id, task.pk, status=status.HTTP_201_CREATED)

        return idempotent(request, create)


class SummaryView(APIView):
    @endpoint(responses={200: serializers.SummarySerializer}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id):
        data = selectors.summary(product_for(request, product_id), request.user)
        return Response(serializers.SummarySerializer(data).data)


class TaskView(APIView):
    @endpoint(responses={200: _DETAIL}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id, task_id):
        return _task_response(request, product_id, task_id)

    @endpoint(
        request=serializers.TaskEditSerializer,
        responses={200: _DETAIL},
        errors=write_errors(c409=f"{_ACTION_409}, dependency_cycle, task_in_progress"),
        tags=TAGS,
    )
    def patch(self, request, product_id, task_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.TaskEditSerializer, request.data, partial=True)
        if "version" not in data:
            data = validated(serializers.VersionSerializer, request.data) | data
        services.edit(request.user, product_id, task_id, **data)
        return _task_response(request, product_id, task_id)


class _ActionView(APIView):
    permission = "content.edit"
    body = serializers.VersionSerializer
    service = None
    with_ip = False

    def post(self, request, product_id, task_id):
        product_for(request, product_id, self.permission)
        data = validated(self.body, request.data)
        if self.with_ip:
            data["ip"] = client_ip_or_none(request)
        self.service(request.user, product_id, task_id, **data)
        return _task_response(request, product_id, task_id)


def _action(name, body, codes, *, permission="content.edit", with_ip=False):
    function = getattr(services, name)

    @endpoint(
        request=body,
        responses={200: _DETAIL},
        errors=write_errors(c409=codes),
        operation_id=f"products_tasks_{name}",
        tags=TAGS,
    )
    def post(self, request, product_id, task_id):
        return _ActionView.post(self, request, product_id, task_id)

    attributes = {
        "post": post,
        "body": body,
        "service": staticmethod(function),
        "permission": permission,
        "with_ip": with_ip,
    }
    return type(f"Task{name.title()}View", (_ActionView,), attributes)


ScheduleView = _action(
    "schedule",
    serializers.ScheduleSerializer,
    f"{_ACTION_409}, task_in_progress",
    with_ip=True,
)
ApproveView = _action(
    "approve",
    serializers.VersionSerializer,
    f"{_ACTION_409}, nothing_to_approve, time_passed",
    permission="content.approve",
    with_ip=True,
)
StartView = _action(
    "start",
    serializers.VersionSerializer,
    f"{_ACTION_409}, task_blocked, approval_required, task_cannot_run_yet, plan_paused, "
    "agent_paused, run_in_progress",
)
# A writing task of Mavio starts the run that writes it.
StartView.service = staticmethod(content.start_task)
CompleteView = _action("complete", serializers.NoteSerializer, _ACTION_409)
FailView = _action("fail", serializers.NoteSerializer, _ACTION_409)
RetryView = _action("retry", serializers.VersionSerializer, _ACTION_409)
CancelView = _action(
    "cancel",
    serializers.CancelSerializer,
    f"{_ACTION_409}, nothing_to_stop",
    with_ip=True,
)
CancelView.service = staticmethod(content.cancel_task)


class CancelImpactView(APIView):
    @endpoint(responses={200: serializers.CancelImpactSerializer}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id, task_id):
        product = product_for(request, product_id)
        task = get_object_or_404(selectors.tasks(product), pk=task_id)
        data = {
            "scopes": services.scopes(task),
            "blocked_by_cancelling": services.dependents_of(task),
        }
        return Response(serializers.CancelImpactSerializer(data).data)


class CalendarView(APIView):
    @endpoint(
        responses={200: serializers.CalendarSerializer},
        errors={**READ_ERRORS, 400: "validation_error"},
        parameters=[serializers.CalendarFilterSerializer],
        tags=TAGS,
    )
    def get(self, request, product_id):
        product = product_for(request, product_id)
        days = validated(serializers.CalendarFilterSerializer, request.query_params)
        if not days:
            first = times.today(product).replace(day=1)
            last = (first + timedelta(days=31)).replace(day=1) - timedelta(days=1)
            days = {"first": first, "last": last}
        data = selectors.calendar(product, days["first"], days["last"])
        return Response(serializers.CalendarSerializer(data).data)
