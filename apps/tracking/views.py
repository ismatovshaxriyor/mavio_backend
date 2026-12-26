from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.client_ip import client_ip_or_none
from apps.core.schema import endpoint
from apps.products.api import READ_ERRORS, product_for, validated, write_errors
from apps.tracking import links, selectors, serializers, services
from apps.tracking.models import Tracking

TAGS = ["tracking"]


def _tracking(request, product_id):
    product = product_for(request, product_id)
    found = Tracking.objects.filter(product=product).first()
    set_up = found or Tracking(destination_url=product.website_url)
    short = bool(links.configured())
    if not found or not short:
        state = "not_configured"
    else:
        state = "active" if found.enabled else "disabled"
    destination = set_up.destination_url or None
    data = {
        "status": state,
        "short_links": short,
        "enabled": set_up.enabled,
        "destination_url": destination,
        "utm_source": set_up.utm_source,
        "utm_medium": set_up.utm_medium,
        "utm_campaign": set_up.utm_campaign,
        "utm_content_per_post": set_up.utm_content_per_post,
        "preview_url": links.with_utm(set_up, destination) if destination else None,
        "clicks": selectors.product_clicks(product),
    }
    return Response(serializers.TrackingSerializer(data).data)


def _link(request, product_id, link_id):
    product = product_for(request, product_id)
    found = get_object_or_404(selectors.all_links(product), pk=link_id)
    return Response(serializers.LinkDetailSerializer(found).data)


class TrackingView(APIView):
    @endpoint(responses={200: serializers.TrackingSerializer}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id):
        return _tracking(request, product_id)

    @endpoint(
        request=serializers.TrackingInputSerializer,
        responses={200: serializers.TrackingSerializer},
        errors=write_errors(),
        tags=TAGS,
    )
    def put(self, request, product_id):
        product_for(request, product_id, "integrations.manage")
        data = validated(serializers.TrackingInputSerializer, request.data)
        services.save(request.user, product_id, ip=client_ip_or_none(request), **data)
        return _tracking(request, product_id)


class TrackingTestView(APIView):
    @endpoint(
        request=serializers.LinkCreateSerializer,
        responses={200: serializers.LinkTestSerializer},
        errors=write_errors(c409="tracking_off", c429="throttled"),
        tags=TAGS,
    )
    def post(self, request, product_id):
        product = product_for(request, product_id, "integrations.manage")
        data = validated(serializers.LinkCreateSerializer, request.data)
        result = services.test(request.user, product_id, **data)
        if result["link"]:
            result["link"] = selectors.all_links(product).get(pk=result["link"].pk)
        return Response(serializers.LinkTestSerializer(result).data)


class LinkListView(generics.ListAPIView):
    serializer_class = serializers.LinkSerializer

    def get_queryset(self):
        return selectors.link_list(product_for(self.request, self.kwargs["product_id"]))

    @endpoint(responses={200: serializers.LinkSerializer(many=True)}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id):
        return super().get(request)

    @endpoint(
        request=serializers.LinkCreateSerializer,
        responses={201: serializers.LinkDetailSerializer},
        errors=write_errors(c409="tracking_off, tracking_not_configured"),
        tags=TAGS,
    )
    def post(self, request, product_id):
        product_for(request, product_id, "content.edit")
        data = validated(serializers.LinkCreateSerializer, request.data)
        link = services.create_link(request.user, product_id, **data)
        response = _link(request, product_id, link.pk)
        response.status_code = status.HTTP_201_CREATED
        return response


class LinkView(APIView):
    @endpoint(responses={200: serializers.LinkDetailSerializer}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id, link_id):
        return _link(request, product_id, link_id)

    @endpoint(
        request=serializers.LinkUpdateSerializer,
        responses={200: serializers.LinkDetailSerializer},
        errors=write_errors(),
        tags=TAGS,
    )
    def patch(self, request, product_id, link_id):
        product_for(request, product_id, "integrations.manage")
        data = validated(serializers.LinkUpdateSerializer, request.data)
        services.set_enabled(
            request.user, product_id, link_id, ip=client_ip_or_none(request), **data
        )
        return _link(request, product_id, link_id)
