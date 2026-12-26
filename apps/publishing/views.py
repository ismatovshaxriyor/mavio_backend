from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.client_ip import client_ip_or_none
from apps.core.idempotency import idempotent
from apps.core.schema import IDEMPOTENCY_KEY, endpoint
from apps.products.api import READ_ERRORS, product_for, validated, write_errors
from apps.publishing import selectors, serializers, services

TAGS = ["publishing"]
_DETAIL = serializers.PublicationDetailSerializer
_NOT_NOW = (
    "version_conflict, agent_paused, channel_not_connected, task_cancelled, checks_blocking, "
    "warnings_unacknowledged, publication_in_progress, publication_uncertain, post_published"
)


def _detail(request, product_id, publication_id, **kwargs):
    product = product_for(request, product_id)
    found = get_object_or_404(selectors.publications(product), pk=publication_id)
    return Response(_DETAIL(found).data, **kwargs)


class PublicationListView(generics.ListAPIView):
    serializer_class = serializers.PublicationSerializer

    def get_queryset(self):
        product = product_for(self.request, self.kwargs["product_id"])
        filters = validated(serializers.PublicationFilterSerializer, self.request.query_params)
        return selectors.publications(product, **filters)

    @endpoint(
        responses={200: serializers.PublicationSerializer(many=True)},
        errors={**READ_ERRORS, 400: "validation_error"},
        parameters=[serializers.PublicationFilterSerializer],
        tags=TAGS,
    )
    def get(self, request, product_id):
        return super().get(request)


class PublicationView(APIView):
    @endpoint(responses={200: _DETAIL}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id, publication_id):
        return _detail(request, product_id, publication_id)


class PublishView(APIView):
    @endpoint(
        request=serializers.PublishSerializer,
        responses={202: _DETAIL},
        errors=write_errors(c409=_NOT_NOW),
        parameters=[IDEMPOTENCY_KEY],
        tags=TAGS,
    )
    def post(self, request, product_id, content_id):
        product_for(request, product_id, "content.approve")
        data = validated(serializers.PublishSerializer, request.data)

        def publish():
            publication = services.publish_now(
                request.user, product_id, content_id, ip=client_ip_or_none(request), **data
            )
            return _detail(request, product_id, publication.pk, status=status.HTTP_202_ACCEPTED)

        return idempotent(request, publish)


class RetryView(APIView):
    @endpoint(
        request=None,
        responses={202: _DETAIL},
        errors=write_errors(c409=f"not_retryable, {_NOT_NOW}"),
        parameters=[IDEMPOTENCY_KEY],
        tags=TAGS,
    )
    def post(self, request, product_id, publication_id):
        product_for(request, product_id, "content.approve")

        def retry():
            services.retry(request.user, product_id, publication_id, ip=client_ip_or_none(request))
            return _detail(request, product_id, publication_id, status=status.HTTP_202_ACCEPTED)

        return idempotent(request, retry)


class MarkPublishedView(APIView):
    @endpoint(
        request=serializers.MarkPublishedSerializer,
        responses={200: _DETAIL},
        errors=write_errors(c409="not_uncertain"),
        tags=TAGS,
    )
    def post(self, request, product_id, publication_id):
        product_for(request, product_id, "content.approve")
        data = validated(serializers.MarkPublishedSerializer, request.data)
        services.mark_published(
            request.user, product_id, publication_id, ip=client_ip_or_none(request), **data
        )
        return _detail(request, product_id, publication_id)


class ConfirmNotSentView(APIView):
    @endpoint(
        request=None,
        responses={200: _DETAIL},
        errors=write_errors(c409="not_uncertain"),
        tags=TAGS,
    )
    def post(self, request, product_id, publication_id):
        product_for(request, product_id, "content.approve")
        services.confirm_not_sent(
            request.user, product_id, publication_id, ip=client_ip_or_none(request)
        )
        return _detail(request, product_id, publication_id)


class ResumePreviewView(APIView):
    @endpoint(
        responses={200: serializers.ResumePreviewSerializer}, errors=READ_ERRORS, tags=["agent"]
    )
    def get(self, request, product_id):
        product = product_for(request, product_id)
        items = {"items": selectors.missed(product)}
        return Response(serializers.ResumePreviewSerializer(items).data)
