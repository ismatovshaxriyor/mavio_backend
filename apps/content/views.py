from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiTypes
from rest_framework import generics, status
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.agent.selectors import run_for
from apps.agent.serializers import RunDetailSerializer
from apps.content import (
    approval,
    checks,
    factcheck,
    images,
    proposals,
    selectors,
    serializers,
    services,
)
from apps.core import files
from apps.core.client_ip import client_ip_or_none
from apps.core.idempotency import idempotent
from apps.core.schema import IDEMPOTENCY_KEY, endpoint
from apps.products.api import READ_ERRORS, product_for, validated, write_errors
from apps.products.uploads import uploaded_file

TAGS = ["content"]
_DETAIL = serializers.ContentDetailSerializer
_EDIT = "version_conflict, version_limit_reached"
_START = {"c429": "throttled", "c503": "ai_not_configured, service_unavailable"}


def _content(request, product_id, content_id, permission="workspace.view"):
    product = product_for(request, product_id, permission)
    return get_object_or_404(selectors.contents(product), pk=content_id)


def _detail(request, product_id, content_id, **kwargs):
    return Response(_DETAIL(_content(request, product_id, content_id)).data, **kwargs)


def _checks(version, scheduled_at=None) -> dict:
    content = version.content
    # Another version than the current one has no planned moment of its own.
    current = version.number == content.current_version
    moment = scheduled_at or (factcheck.planned(content) if current else None)
    state, _ = factcheck.state(version, moment)
    seen = {ack.key: ack.by_name for ack in version.acknowledgements.all()}
    items = [
        {
            "key": issue.key,
            "code": issue.code,
            "level": issue.level,
            "topic": issue.topic or None,
            "detail": issue.detail,
            "fact_id": issue.fact_id,
            "fact": issue.fact,
            "quote": issue.quote,
            "acknowledged_by": seen.get(issue.key),
        }
        for issue in checks.run(version, moment=moment)
    ]
    return {
        "version": version.number,
        "blocking": sum(item["level"] == checks.BLOCKING for item in items),
        "warnings_open": sum(
            item["level"] == checks.WARNING and not item["acknowledged_by"] for item in items
        ),
        "items": items,
        "fact_check": state,
    }


def _file(image) -> HttpResponse:
    """The bytes of a stored image, for those who were let this far."""
    if image is None:
        raise Http404
    try:
        with files.storage().open(image.file) as stored:
            data = stored.read()
    except FileNotFoundError:
        raise Http404 from None
    response = HttpResponse(data, content_type=image.content_type)
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, max-age=300"
    return response


class ContentListView(generics.ListAPIView):
    serializer_class = serializers.ContentSerializer

    def get_queryset(self):
        product = product_for(self.request, self.kwargs["product_id"])
        filters = validated(serializers.ContentFilterSerializer, self.request.query_params)
        return selectors.contents(product, **filters)

    @endpoint(
        responses={200: serializers.ContentSerializer(many=True)},
        errors={**READ_ERRORS, 400: "validation_error"},
        parameters=[serializers.ContentFilterSerializer],
        tags=TAGS,
    )
    def get(self, request, product_id):
        return super().get(request)

    @endpoint(
        request=serializers.ContentCreateSerializer,
        responses={201: _DETAIL},
        errors=write_errors(c409="content_limit_reached, idempotency_conflict"),
        parameters=[IDEMPOTENCY_KEY],
        tags=TAGS,
    )
    def post(self, request, product_id):
        product_for(request, product_id, "content.edit")

        def create():
            data = validated(serializers.ContentCreateSerializer, request.data)
            content = services.create(request.user, product_id, **data)
            return _detail(request, product_id, content.pk, status=status.HTTP_201_CREATED)

        return idempotent(request, create)


class GenerateView(APIView):
    @endpoint(
        request=serializers.GenerateSerializer,
        responses={202: RunDetailSerializer},
        errors=write_errors(
            c409="content_limit_reached, run_in_progress, agent_paused, idempotency_conflict",
            **_START,
        ),
        parameters=[IDEMPOTENCY_KEY],
        tags=TAGS,
    )
    def post(self, request, product_id):
        product_for(request, product_id, "content.edit")

        def create():
            config = dict(validated(serializers.GenerateSerializer, request.data))
            run = services.generate(request.user, product_id, config)
            run = run_for(request.user, run.pk)
            return Response(RunDetailSerializer(run).data, status=status.HTTP_202_ACCEPTED)

        return idempotent(request, create)


class ContentView(APIView):
    @endpoint(responses={200: _DETAIL}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id, content_id):
        return _detail(request, product_id, content_id)


class VersionListView(generics.ListAPIView):
    serializer_class = serializers.VersionSummarySerializer
    pagination_class = None

    @endpoint(
        responses={200: serializers.VersionSummarySerializer(many=True)},
        errors=READ_ERRORS,
        tags=TAGS,
    )
    def get(self, request, product_id, content_id):
        content = _content(request, product_id, content_id)
        data = serializers.VersionSummarySerializer(selectors.versions(content), many=True).data
        return Response(data)

    @endpoint(
        request=serializers.ContentEditSerializer,
        responses={200: _DETAIL},
        errors=write_errors(c409=_EDIT),
        tags=TAGS,
    )
    def post(self, request, product_id, content_id):
        product_for(request, product_id, "content.edit")
        data = dict(validated(serializers.ContentEditSerializer, request.data))
        services.edit(request.user, product_id, content_id, **data)
        return _detail(request, product_id, content_id)


class VersionView(APIView):
    @endpoint(responses={200: serializers.VersionSerializer}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id, content_id, number):
        content = _content(request, product_id, content_id)
        version = selectors.version(content, number)
        return Response(serializers.VersionSerializer(version).data)


class CompareView(APIView):
    @endpoint(responses={200: serializers.ComparisonSerializer}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id, content_id, number, other_number):
        content = _content(request, product_id, content_id)
        data = selectors.compare(
            selectors.version(content, number), selectors.version(content, other_number)
        )
        return Response(serializers.ComparisonSerializer(data).data)


class ChecksView(APIView):
    @endpoint(
        responses={200: serializers.ChecksSerializer},
        errors={**READ_ERRORS, 400: "validation_error"},
        parameters=[serializers.PlannedSerializer],
        tags=TAGS,
    )
    def get(self, request, product_id, content_id, number):
        content = _content(request, product_id, content_id)
        asked = validated(serializers.PlannedSerializer, request.query_params)
        response = _checks(selectors.version(content, number), **asked)
        return Response(serializers.ChecksSerializer(response).data)


class FactCheckView(APIView):
    @endpoint(
        request=serializers.FactCheckRequestSerializer,
        responses={202: serializers.ChecksSerializer},
        errors=write_errors(
            c402="ai_budget_exceeded",
            c409="version_conflict, agent_paused",
            c429="throttled",
            c503="ai_not_configured",
        ),
        tags=TAGS,
    )
    def post(self, request, product_id, content_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.FactCheckRequestSerializer, request.data)
        factcheck.ask(request.user, product_id, content_id, **data)
        content = _content(request, product_id, content_id)
        version = selectors.version(content, data["version"])
        response = _checks(version, data.get("scheduled_at"))
        return Response(
            serializers.ChecksSerializer(response).data, status=status.HTTP_202_ACCEPTED
        )


class AcknowledgeView(APIView):
    @endpoint(
        request=serializers.AcknowledgeSerializer,
        responses={200: serializers.ChecksSerializer},
        errors=write_errors(c409="check_not_found, check_blocking"),
        tags=TAGS,
    )
    def post(self, request, product_id, content_id, number):
        product_for(request, product_id, "content.approve")
        data = validated(serializers.AcknowledgeSerializer, request.data)
        version = services.acknowledge(request.user, product_id, content_id, number=number, **data)
        response = _checks(version, data.get("scheduled_at"))
        return Response(serializers.ChecksSerializer(response).data)


class ImageView(APIView):
    parser_classes = [MultiPartParser]

    @endpoint(
        request={"multipart/form-data": serializers.ContentImageSerializer},
        responses={200: _DETAIL},
        errors=write_errors(c400="invalid_image", c409=_EDIT, c413="file_too_large"),
        parameters=[IDEMPOTENCY_KEY],
        tags=TAGS,
    )
    def post(self, request, product_id, content_id):
        product_for(request, product_id, "content.edit")

        def create():
            upload = uploaded_file(request, images.MAX_BYTES)
            data = validated(serializers.ContentImageSerializer, request.data)
            services.set_image(
                request.user, product_id, content_id, version=data["version"], upload=upload
            )
            return _detail(request, product_id, content_id)

        with files.discard_on_rollback():
            return idempotent(request, create)


class VersionImageView(APIView):
    @endpoint(responses={(200, "image/*"): OpenApiTypes.BINARY}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id, content_id, number):
        content = _content(request, product_id, content_id)
        return _file(selectors.version(content, number).image)


class TrackLinksView(APIView):
    @endpoint(
        request=serializers.VersionRequestSerializer,
        responses={200: _DETAIL},
        errors=write_errors(
            c409=f"{_EDIT}, publication_in_progress, publication_uncertain, post_published"
        ),
        tags=TAGS,
    )
    def post(self, request, product_id, content_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.VersionRequestSerializer, request.data)
        services.track_links(request.user, product_id, content_id, **data)
        return _detail(request, product_id, content_id)


class RestoreView(APIView):
    @endpoint(
        request=serializers.RestoreSerializer,
        responses={200: _DETAIL},
        errors=write_errors(c409=_EDIT),
        tags=TAGS,
    )
    def post(self, request, product_id, content_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.RestoreSerializer, request.data)
        services.restore(request.user, product_id, content_id, **data)
        return _detail(request, product_id, content_id)


class DuplicateView(APIView):
    @endpoint(
        request=None,
        responses={201: _DETAIL},
        errors=write_errors(c409="content_limit_reached, idempotency_conflict"),
        parameters=[IDEMPOTENCY_KEY],
        tags=TAGS,
    )
    def post(self, request, product_id, content_id):
        product_for(request, product_id, "content.edit")

        def create():
            copy = services.duplicate(request.user, product_id, content_id)
            return _detail(request, product_id, copy.pk, status=status.HTTP_201_CREATED)

        with files.discard_on_rollback():
            return idempotent(request, create)


class ReviseView(APIView):
    @endpoint(
        request=serializers.ReviseContentSerializer,
        responses={202: serializers.ContentSuggestionSerializer},
        errors=write_errors(
            c409="version_conflict, content_empty, run_in_progress, agent_paused, "
            "idempotency_conflict",
            **_START,
        ),
        parameters=[IDEMPOTENCY_KEY],
        tags=TAGS,
    )
    def post(self, request, product_id, content_id):
        product_for(request, product_id, "content.edit")

        def create():
            data = validated(serializers.ReviseContentSerializer, request.data)
            suggestion = services.request_revision(request.user, product_id, content_id, **data)
            suggestion.refresh_from_db()
            return Response(
                serializers.ContentSuggestionSerializer(suggestion).data,
                status=status.HTTP_202_ACCEPTED,
            )

        return idempotent(request, create)


class SuggestionView(APIView):
    @endpoint(
        responses={200: serializers.ContentSuggestionSerializer}, errors=READ_ERRORS, tags=TAGS
    )
    def get(self, request, product_id, content_id, revision_id):
        content = _content(request, product_id, content_id)
        suggestion = get_object_or_404(content.suggestions, pk=revision_id)
        return Response(serializers.ContentSuggestionSerializer(suggestion).data)


class AcceptView(APIView):
    @endpoint(
        request=serializers.VersionRequestSerializer,
        responses={200: _DETAIL},
        errors=write_errors(c409=f"{_EDIT}, suggestion_not_ready, suggestion_outdated"),
        tags=TAGS,
    )
    def post(self, request, product_id, content_id, revision_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.VersionRequestSerializer, request.data)
        services.accept_suggestion(request.user, product_id, content_id, revision_id, **data)
        return _detail(request, product_id, content_id)


class DiscardView(APIView):
    @endpoint(
        request=None,
        responses={200: serializers.ContentSuggestionSerializer},
        errors=write_errors(c409="suggestion_not_ready"),
        tags=TAGS,
    )
    def post(self, request, product_id, content_id, revision_id):
        product_for(request, product_id, "content.edit")
        suggestion = services.discard_suggestion(request.user, product_id, content_id, revision_id)
        return Response(serializers.ContentSuggestionSerializer(suggestion).data)


class SummaryView(APIView):
    @endpoint(responses={200: serializers.ContentSummarySerializer}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id):
        data = selectors.summary(product_for(request, product_id))
        return Response(serializers.ContentSummarySerializer(data).data)


class _DecisionView(APIView):
    permission = "content.approve"
    body = serializers.VersionRequestSerializer
    service = None

    def post(self, request, product_id, content_id):
        product_for(request, product_id, self.permission)
        data = validated(self.body, request.data)
        self.service(request.user, product_id, content_id, ip=client_ip_or_none(request), **data)
        return _detail(request, product_id, content_id)


def _decision(name, body, codes, *, permission="content.approve"):
    @endpoint(
        request=body,
        responses={200: _DETAIL},
        errors=write_errors(c409=f"version_conflict, {codes}" if codes else "version_conflict"),
        operation_id=f"products_content_{name}",
        tags=TAGS,
    )
    def post(self, request, product_id, content_id):
        return _DecisionView.post(self, request, product_id, content_id)

    attributes = {
        "post": post,
        "body": body,
        "service": staticmethod(getattr(approval, name)),
        "permission": permission,
    }
    return type(f"Content{name.title()}View", (_DecisionView,), attributes)


_CONFIRM = (
    "task_cancelled, plan_paused, task_has_scheduled_post, checks_blocking, warnings_unacknowledged"
)
SubmitView = _decision(
    "submit",
    serializers.SubmitSerializer,
    "already_approved, content_empty",
    permission="content.edit",
)
WithdrawView = _decision(
    "withdraw",
    serializers.VersionRequestSerializer,
    "nothing_to_withdraw",
    permission="content.edit",
)
ApproveView = _decision("approve", serializers.ApproveSerializer, _CONFIRM)
RequestChangesView = _decision("request_changes", serializers.RequestChangesSerializer, "")
ScheduleView = _decision(
    "schedule", serializers.ContentScheduleSerializer, f"not_approved, {_CONFIRM}"
)
UnscheduleView = _decision("unschedule", serializers.VersionRequestSerializer, "not_scheduled")


def _proposal(request, product_id, content_id, picture_id):
    content = _content(request, product_id, content_id)
    proposal = get_object_or_404(content.image_proposals.select_related("image"), pk=picture_id)
    proposal.content = content
    return proposal


class ImageProposalListView(APIView):
    @endpoint(
        responses={200: serializers.ImageProposalSerializer(many=True)},
        errors=READ_ERRORS,
        tags=TAGS,
    )
    def get(self, request, product_id, content_id):
        content = _content(request, product_id, content_id)
        found = list(content.image_proposals.select_related("image").order_by("-created_at")[:20])
        for proposal in found:
            proposal.content = content
        return Response(serializers.ImageProposalSerializer(found, many=True).data)

    @endpoint(
        request=serializers.ImageProposalRequestSerializer,
        responses={202: serializers.ImageProposalSerializer},
        errors=write_errors(
            c409="version_conflict, content_empty, run_in_progress, agent_paused, "
            "idempotency_conflict",
            **_START,
        ),
        parameters=[IDEMPOTENCY_KEY],
        tags=TAGS,
    )
    def post(self, request, product_id, content_id):
        product_for(request, product_id, "content.edit")

        def create():
            data = validated(serializers.ImageProposalRequestSerializer, request.data)
            proposal = proposals.propose(request.user, product_id, content_id, **data)
            proposal = _proposal(request, product_id, content_id, proposal.pk)
            return Response(
                serializers.ImageProposalSerializer(proposal).data,
                status=status.HTTP_202_ACCEPTED,
            )

        return idempotent(request, create)


class ImageProposalView(APIView):
    @endpoint(responses={200: serializers.ImageProposalSerializer}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id, content_id, picture_id):
        proposal = _proposal(request, product_id, content_id, picture_id)
        return Response(serializers.ImageProposalSerializer(proposal).data)


class ImageProposalImageView(APIView):
    @endpoint(responses={(200, "image/*"): OpenApiTypes.BINARY}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id, content_id, picture_id):
        return _file(_proposal(request, product_id, content_id, picture_id).image)


class ImageProposalAcceptView(APIView):
    @endpoint(
        request=serializers.VersionRequestSerializer,
        responses={200: _DETAIL},
        errors=write_errors(
            c409=f"{_EDIT}, proposal_not_ready, publication_in_progress, "
            "publication_uncertain, post_published"
        ),
        tags=TAGS,
    )
    def post(self, request, product_id, content_id, picture_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.VersionRequestSerializer, request.data)
        proposals.accept(request.user, product_id, content_id, picture_id, **data)
        return _detail(request, product_id, content_id)


class ImageProposalDismissView(APIView):
    @endpoint(
        request=None,
        responses={200: serializers.ImageProposalSerializer},
        errors=write_errors(c409="proposal_not_ready"),
        tags=TAGS,
    )
    def post(self, request, product_id, content_id, picture_id):
        product_for(request, product_id, "content.edit")
        proposals.dismiss(request.user, product_id, content_id, picture_id)
        proposal = _proposal(request, product_id, content_id, picture_id)
        return Response(serializers.ImageProposalSerializer(proposal).data)
