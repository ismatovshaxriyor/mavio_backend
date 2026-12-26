from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils.http import content_disposition_header
from drf_spectacular.utils import OpenApiTypes
from rest_framework import generics, status
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import files
from apps.core.client_ip import client_ip_or_none
from apps.core.idempotency import idempotent
from apps.core.schema import IDEMPOTENCY_KEY, endpoint
from apps.intelligence import selectors, serializers, services
from apps.intelligence.models import (
    Audience,
    BrandGuideline,
    Competitor,
    KnowledgeSource,
    SourceType,
)
from apps.products.api import (
    READ_ERRORS,
    WRITE_ERRORS,
    product_for,
    validated,
    write_errors,
)
from apps.products.uploads import optional_file

FILTER_ERRORS = {**READ_ERRORS, 400: "validation_error"}


def _product(view):
    return product_for(view.request, view.kwargs["product_id"])


def _data(serializer_class, row, **kwargs):
    return Response(serializer_class(row).data, **kwargs)


class OverviewView(APIView):
    @endpoint(
        responses={200: serializers.OverviewSerializer},
        errors=READ_ERRORS,
        tags=["intelligence"],
    )
    def get(self, request, product_id):
        overview = selectors.overview(product_for(request, product_id))
        return _data(serializers.OverviewSerializer, overview)


class SourceListView(generics.ListAPIView):
    serializer_class = serializers.SourceSerializer
    parser_classes = [JSONParser, MultiPartParser]

    def get_queryset(self):
        product = _product(self)
        filters = validated(serializers.SourceFilterSerializer, self.request.query_params)
        return selectors.sources(product, **filters)

    @endpoint(
        responses={200: serializers.SourceSerializer(many=True)},
        errors=FILTER_ERRORS,
        parameters=[serializers.SourceFilterSerializer],
        tags=["sources"],
    )
    def get(self, request, product_id):
        return super().get(request)

    @endpoint(
        request={
            "application/json": serializers.SourceCreateSerializer,
            "multipart/form-data": serializers.SourceCreateSerializer,
        },
        responses={201: serializers.SourceSerializer},
        errors=write_errors(
            c400="unsupported_file",
            c409="source_limit_reached, idempotency_conflict",
            c413="file_too_large",
            c429="throttled",
            c503="service_unavailable",
        ),
        parameters=[IDEMPOTENCY_KEY],
        tags=["sources"],
    )
    def post(self, request, product_id):
        product_for(request, product_id, "content.edit")
        upload = None
        if request.content_type.startswith("multipart/"):
            upload = optional_file(request, services.MAX_DOCUMENT_BYTES)

        def create():
            data = validated(serializers.SourceCreateSerializer, request.data)
            data.pop("file", None)
            source = services.create_source(
                request.user,
                product_id,
                ip=client_ip_or_none(request),
                upload=upload,
                **data,
            )
            return _data(serializers.SourceSerializer, source, status=status.HTTP_201_CREATED)

        # Around the key's transaction too: it can still fail after the source was made.
        with files.discard_on_rollback():
            return idempotent(request, create)


class SourceDetailView(APIView):
    @endpoint(
        responses={200: serializers.SourceDetailSerializer},
        errors=READ_ERRORS,
        tags=["sources"],
    )
    def get(self, request, product_id, source_id):
        product = product_for(request, product_id)
        source = get_object_or_404(KnowledgeSource, pk=source_id, product=product)
        return _data(serializers.SourceDetailSerializer, source)

    @endpoint(
        request=serializers.SourceUpdateSerializer,
        responses={200: serializers.SourceDetailSerializer},
        errors=WRITE_ERRORS,
        tags=["sources"],
    )
    def patch(self, request, product_id, source_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.SourceUpdateSerializer, request.data)
        source = services.update_source(request.user, product_id, source_id, **data)
        return _data(serializers.SourceDetailSerializer, source)

    @endpoint(request=None, responses={204: None}, errors=WRITE_ERRORS, tags=["sources"])
    def delete(self, request, product_id, source_id):
        product_for(request, product_id, "content.edit")
        services.delete_source(request.user, product_id, source_id, ip=client_ip_or_none(request))
        return Response(status=status.HTTP_204_NO_CONTENT)


class SourceResyncView(APIView):
    @endpoint(
        request=None,
        responses={202: serializers.SourceSerializer},
        errors=write_errors(
            c409="sync_in_progress, not_syncable", c429="throttled", c503="service_unavailable"
        ),
        tags=["sources"],
    )
    def post(self, request, product_id, source_id):
        product_for(request, product_id, "content.edit")
        source = services.resync_source(request.user, product_id, source_id)
        return _data(serializers.SourceSerializer, source, status=status.HTTP_202_ACCEPTED)


class SourceFileView(APIView):
    @endpoint(
        responses={(200, "application/octet-stream"): OpenApiTypes.BINARY},
        errors=READ_ERRORS,
        tags=["sources"],
    )
    def get(self, request, product_id, source_id):
        product = product_for(request, product_id)
        source = get_object_or_404(
            KnowledgeSource, pk=source_id, product=product, type=SourceType.DOCUMENT
        )
        try:
            with files.storage().open(source.file) as stored:
                content = stored.read()
        except FileNotFoundError:
            raise Http404 from None
        response = HttpResponse(
            content,
            content_type="application/pdf"
            if source.file.endswith(".pdf")
            else "text/plain; charset=utf-8",
        )
        response["Content-Disposition"] = content_disposition_header(True, source.file_name)
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response


class FactListView(generics.ListAPIView):
    serializer_class = serializers.FactSerializer

    def get_queryset(self):
        product = _product(self)
        filters = validated(serializers.FactFilterSerializer, self.request.query_params)
        return selectors.facts(product, **filters)

    @endpoint(
        responses={200: serializers.FactSerializer(many=True)},
        errors=FILTER_ERRORS,
        parameters=[serializers.FactFilterSerializer],
        tags=["facts"],
    )
    def get(self, request, product_id):
        return super().get(request)

    @endpoint(
        request=serializers.FactCreateSerializer,
        responses={201: serializers.FactSerializer},
        errors=write_errors(c409="fact_exists, fact_limit_reached"),
        tags=["facts"],
    )
    def post(self, request, product_id):
        product = product_for(request, product_id, "content.edit")
        data = validated(serializers.FactCreateSerializer, request.data)
        fact = services.create_fact(request.user, product_id, ip=client_ip_or_none(request), **data)
        return _fact_response(product, fact.pk, status=status.HTTP_201_CREATED)


def _fact_response(product, fact_id, **kwargs):
    fact = get_object_or_404(selectors.facts(product), pk=fact_id)
    return _data(serializers.FactSerializer, fact, **kwargs)


class FactDetailView(APIView):
    @endpoint(responses={200: serializers.FactSerializer}, errors=READ_ERRORS, tags=["facts"])
    def get(self, request, product_id, fact_id):
        return _fact_response(product_for(request, product_id), fact_id)

    @endpoint(
        request=serializers.FactUpdateSerializer,
        responses={200: serializers.FactSerializer},
        errors=write_errors(c409="version_conflict"),
        tags=["facts"],
    )
    def patch(self, request, product_id, fact_id):
        product = product_for(request, product_id, "content.edit")
        data = validated(serializers.FactUpdateSerializer, request.data)
        services.update_fact(
            request.user, product_id, fact_id, ip=client_ip_or_none(request), **data
        )
        return _fact_response(product, fact_id)

    @endpoint(request=None, responses={204: None}, errors=WRITE_ERRORS, tags=["facts"])
    def delete(self, request, product_id, fact_id):
        product_for(request, product_id, "content.edit")
        services.delete_fact(request.user, product_id, fact_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class FactConfirmView(APIView):
    @endpoint(
        request=serializers.FactConfirmSerializer,
        responses={200: serializers.FactSerializer},
        errors=write_errors(c409="version_conflict"),
        tags=["facts"],
    )
    def post(self, request, product_id, fact_id):
        product = product_for(request, product_id, "content.edit")
        data = validated(serializers.FactConfirmSerializer, request.data)
        services.confirm_fact(
            request.user, product_id, fact_id, ip=client_ip_or_none(request), **data
        )
        return _fact_response(product, fact_id)


class ConflictListView(generics.ListAPIView):
    serializer_class = serializers.ConflictSerializer

    def get_queryset(self):
        product = _product(self)
        filters = validated(serializers.ConflictFilterSerializer, self.request.query_params)
        return selectors.conflicts(product, **filters)

    @endpoint(
        responses={200: serializers.ConflictSerializer(many=True)},
        errors=FILTER_ERRORS,
        parameters=[serializers.ConflictFilterSerializer],
        tags=["conflicts"],
    )
    def get(self, request, product_id):
        return super().get(request)


class ConflictResolveView(APIView):
    @endpoint(
        request=serializers.ConflictResolveSerializer,
        responses={200: serializers.ConflictSerializer},
        errors=write_errors(c409="conflict_resolved, version_conflict"),
        tags=["conflicts"],
    )
    def post(self, request, product_id, conflict_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.ConflictResolveSerializer, request.data)
        conflict = services.resolve_conflict(
            request.user, product_id, conflict_id, ip=client_ip_or_none(request), **data
        )
        return _data(serializers.ConflictSerializer, conflict)


class AudienceListView(generics.ListAPIView):
    serializer_class = serializers.AudienceSerializer

    def get_queryset(self):
        return Audience.objects.filter(product=_product(self))

    @endpoint(
        responses={200: serializers.AudienceSerializer(many=True)},
        errors=READ_ERRORS,
        tags=["audiences"],
    )
    def get(self, request, product_id):
        return super().get(request)

    @endpoint(
        request=serializers.AudienceWriteSerializer,
        responses={201: serializers.AudienceSerializer},
        errors=write_errors(c409="primary_audience_exists, audience_limit_reached"),
        tags=["audiences"],
    )
    def post(self, request, product_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.AudienceWriteSerializer, request.data)
        audience = services.create_audience(request.user, product_id, **data)
        return _data(serializers.AudienceSerializer, audience, status=status.HTTP_201_CREATED)


class AudienceDetailView(APIView):
    @endpoint(
        responses={200: serializers.AudienceSerializer}, errors=READ_ERRORS, tags=["audiences"]
    )
    def get(self, request, product_id, audience_id):
        product = product_for(request, product_id)
        audience = get_object_or_404(Audience, pk=audience_id, product=product)
        return _data(serializers.AudienceSerializer, audience)

    @endpoint(
        request=serializers.AudienceWriteSerializer,
        responses={200: serializers.AudienceSerializer},
        errors=write_errors(c409="primary_audience_exists"),
        tags=["audiences"],
    )
    def patch(self, request, product_id, audience_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.AudienceWriteSerializer, request.data, partial=True)
        audience = services.update_audience(request.user, product_id, audience_id, **data)
        return _data(serializers.AudienceSerializer, audience)

    @endpoint(request=None, responses={204: None}, errors=WRITE_ERRORS, tags=["audiences"])
    def delete(self, request, product_id, audience_id):
        product_for(request, product_id, "content.edit")
        services.delete_audience(request.user, product_id, audience_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class CompetitorListView(generics.ListAPIView):
    serializer_class = serializers.CompetitorSerializer

    def get_queryset(self):
        return Competitor.objects.filter(product=_product(self))

    @endpoint(
        responses={200: serializers.CompetitorSerializer(many=True)},
        errors=READ_ERRORS,
        tags=["competitors"],
    )
    def get(self, request, product_id):
        return super().get(request)

    @endpoint(
        request=serializers.CompetitorWriteSerializer,
        responses={201: serializers.CompetitorSerializer},
        errors=write_errors(c409="competitor_limit_reached"),
        tags=["competitors"],
    )
    def post(self, request, product_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.CompetitorWriteSerializer, request.data)
        competitor = services.create_competitor(request.user, product_id, **data)
        return _data(serializers.CompetitorSerializer, competitor, status=status.HTTP_201_CREATED)


class CompetitorDetailView(APIView):
    @endpoint(
        responses={200: serializers.CompetitorSerializer},
        errors=READ_ERRORS,
        tags=["competitors"],
    )
    def get(self, request, product_id, competitor_id):
        product = product_for(request, product_id)
        competitor = get_object_or_404(Competitor, pk=competitor_id, product=product)
        return _data(serializers.CompetitorSerializer, competitor)

    @endpoint(
        request=serializers.CompetitorWriteSerializer,
        responses={200: serializers.CompetitorSerializer},
        errors=WRITE_ERRORS,
        tags=["competitors"],
    )
    def patch(self, request, product_id, competitor_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.CompetitorWriteSerializer, request.data, partial=True)
        competitor = services.update_competitor(request.user, product_id, competitor_id, **data)
        return _data(serializers.CompetitorSerializer, competitor)

    @endpoint(request=None, responses={204: None}, errors=WRITE_ERRORS, tags=["competitors"])
    def delete(self, request, product_id, competitor_id):
        product_for(request, product_id, "content.edit")
        services.delete_competitor(request.user, product_id, competitor_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class BrandView(APIView):
    @endpoint(responses={200: serializers.BrandSerializer}, errors=READ_ERRORS, tags=["brand"])
    def get(self, request, product_id):
        product = product_for(request, product_id)
        brand = BrandGuideline.objects.filter(product=product).first()
        return _data(serializers.BrandSerializer, brand or BrandGuideline(product=product))

    @endpoint(
        request=serializers.BrandWriteSerializer,
        responses={200: serializers.BrandSerializer},
        errors=WRITE_ERRORS,
        tags=["brand"],
    )
    def put(self, request, product_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.BrandWriteSerializer, request.data)
        brand = services.set_brand(request.user, product_id, ip=client_ip_or_none(request), **data)
        return _data(serializers.BrandSerializer, brand)
