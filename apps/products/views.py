from django.http import Http404, HttpResponse
from drf_spectacular.utils import OpenApiTypes
from rest_framework import generics, status
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.agent.pipelines import analyze_product
from apps.agent.selectors import latest_run
from apps.core import files
from apps.core.client_ip import client_ip_or_none
from apps.core.idempotency import idempotent
from apps.core.schema import IDEMPOTENCY_KEY, endpoint
from apps.products import images, selectors, serializers, services
from apps.products.api import READ_ERRORS, WRITE_ERRORS, product_for, validated, write_errors
from apps.products.uploads import uploaded_file
from apps.workspaces.access import get_workspace_or_404, require


def _response(product, **kwargs):
    return Response(serializers.ProductSerializer(product).data, **kwargs)


class ProductListView(generics.ListAPIView):
    serializer_class = serializers.ProductSerializer

    def get_queryset(self):
        membership = get_workspace_or_404(self.request.user, self.kwargs["workspace_id"]).membership
        filters = validated(serializers.ProductFilterSerializer, self.request.query_params)
        return selectors.products(membership, **filters)

    @endpoint(
        responses={200: serializers.ProductSerializer(many=True)},
        errors={**READ_ERRORS, 400: "validation_error"},
        parameters=[serializers.ProductFilterSerializer],
        tags=["products"],
    )
    def get(self, request, workspace_id):
        return super().get(request)

    @endpoint(
        request=serializers.ProductWriteSerializer,
        responses={201: serializers.ProductSerializer},
        errors={
            400: "validation_error",
            401: "not_authenticated",
            403: "permission_denied, email_not_verified, csrf_failed",
            404: "not_found",
            409: "idempotency_conflict",
        },
        parameters=[IDEMPOTENCY_KEY],
        tags=["products"],
    )
    def post(self, request, workspace_id):
        require(get_workspace_or_404(request.user, workspace_id).membership, "product.manage")

        def create():
            data = validated(serializers.ProductWriteSerializer, request.data)
            product = services.create_product(
                request.user, workspace_id, ip=client_ip_or_none(request), **data
            )
            return _response(product, status=status.HTTP_201_CREATED)

        return idempotent(request, create)


class ProductDetailView(APIView):
    @endpoint(responses={200: serializers.ProductSerializer}, errors=READ_ERRORS, tags=["products"])
    def get(self, request, product_id):
        return _response(product_for(request, product_id))

    @endpoint(
        request=serializers.ProductWriteSerializer,
        responses={200: serializers.ProductSerializer},
        errors=WRITE_ERRORS,
        tags=["products"],
    )
    def patch(self, request, product_id):
        product_for(request, product_id, "product.manage")
        data = validated(serializers.ProductWriteSerializer, request.data, partial=True)
        product = services.update_product(
            request.user, product_id, ip=client_ip_or_none(request), **data
        )
        return _response(product)

    @endpoint(
        request=serializers.DeleteProductSerializer,
        responses={204: None},
        errors={
            400: "validation_error, confirm_name_mismatch",
            401: "not_authenticated",
            403: "permission_denied, email_not_verified, csrf_failed",
            404: "not_found",
        },
        tags=["products"],
    )
    def delete(self, request, product_id):
        product_for(request, product_id, "product.delete")
        data = validated(serializers.DeleteProductSerializer, request.data)
        services.delete_product(request.user, product_id, ip=client_ip_or_none(request), **data)
        return Response(status=status.HTTP_204_NO_CONTENT)


LIFECYCLE_ERRORS = {code: names for code, names in WRITE_ERRORS.items() if code in (401, 403, 404)}


class ProductArchiveView(APIView):
    @endpoint(
        request=None,
        responses={200: serializers.ProductSerializer},
        errors=LIFECYCLE_ERRORS,
        tags=["products"],
    )
    def post(self, request, product_id):
        product_for(request, product_id, "product.manage")
        product = services.archive_product(request.user, product_id, ip=client_ip_or_none(request))
        return _response(product)


class ProductRestoreView(APIView):
    @endpoint(
        request=None,
        responses={200: serializers.ProductSerializer},
        errors=LIFECYCLE_ERRORS,
        tags=["products"],
    )
    def post(self, request, product_id):
        product_for(request, product_id, "product.manage")
        product = services.restore_product(request.user, product_id, ip=client_ip_or_none(request))
        return _response(product)


class ProductIconView(APIView):
    parser_classes = [MultiPartParser]

    @endpoint(
        responses={(200, "image/png"): OpenApiTypes.BINARY},
        errors=READ_ERRORS,
        tags=["products"],
    )
    def get(self, request, product_id):
        product = product_for(request, product_id)
        if not product.icon:
            raise Http404
        try:
            with files.storage().open(product.icon) as stored:
                content = stored.read()
        except FileNotFoundError:
            raise Http404 from None
        response = HttpResponse(content, content_type="image/png")
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, max-age=300"
        return response

    @endpoint(
        request={"multipart/form-data": serializers.IconSerializer},
        responses={200: serializers.ProductSerializer},
        errors=write_errors(c400="invalid_image", c413="file_too_large"),
        tags=["products"],
    )
    def put(self, request, product_id):
        product_for(request, product_id, "product.manage")
        upload = uploaded_file(request, images.MAX_BYTES)
        product = services.set_icon(request.user, product_id, upload, ip=client_ip_or_none(request))
        return _response(product)

    @endpoint(request=None, responses={204: None}, errors=WRITE_ERRORS, tags=["products"])
    def delete(self, request, product_id):
        product_for(request, product_id, "product.manage")
        services.remove_icon(request.user, product_id, ip=client_ip_or_none(request))
        return Response(status=status.HTTP_204_NO_CONTENT)


def _onboarding_response(product):
    onboarding = product.onboarding
    onboarding.steps = selectors.onboarding_steps(product)
    run = latest_run(product, analyze_product.NAME)
    onboarding.analysis = {"run_id": run.pk, "status": run.status} if run else None
    return Response(serializers.OnboardingSerializer(onboarding).data)


class OnboardingView(APIView):
    @endpoint(
        responses={200: serializers.OnboardingSerializer},
        errors=READ_ERRORS,
        tags=["onboarding"],
    )
    def get(self, request, product_id):
        return _onboarding_response(product_for(request, product_id))

    @endpoint(
        request=serializers.OnboardingWriteSerializer,
        responses={200: serializers.OnboardingSerializer},
        errors=WRITE_ERRORS,
        tags=["onboarding"],
    )
    def patch(self, request, product_id):
        product_for(request, product_id, "product.manage")
        data = validated(serializers.OnboardingWriteSerializer, request.data)
        return _onboarding_response(services.save_onboarding(request.user, product_id, **data))


class OnboardingFinishView(APIView):
    @endpoint(
        request=None,
        responses={200: serializers.OnboardingSerializer},
        errors=write_errors(c409="onboarding_incomplete"),
        tags=["onboarding"],
    )
    def post(self, request, product_id):
        product_for(request, product_id, "product.manage")
        product = services.finish_onboarding(
            request.user, product_id, ip=client_ip_or_none(request)
        )
        return _onboarding_response(product)
