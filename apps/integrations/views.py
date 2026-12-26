from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters
from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.serializers import AuditEventSerializer
from apps.core.client_ip import client_ip_or_none
from apps.core.schema import endpoint
from apps.integrations import selectors, serializers, services, telegram
from apps.integrations.models import TelegramConnection
from apps.products.api import READ_ERRORS, product_for, validated, write_errors
from apps.publishing.models import Publication, PublicationStatus
from apps.workspaces.access import get_workspace_or_404, require
from apps.workspaces.permissions import has_permission

TAGS = ["telegram"]
_CONNECT = {
    "c400": "token_rejected, channel_unavailable, not_a_channel",
    "c429": "throttled",
    "c503": "telegram_unavailable",
}


def _data(product) -> dict:
    connection = selectors.connection(product) or TelegramConnection()
    manages = has_permission(product.membership.role, "integrations.manage")
    sent = Publication.objects.filter(product=product)
    last = sent.filter(status=PublicationStatus.PUBLISHED).order_by("-published_at").first()
    present = connection.status != "disconnected" and connection.bot_id is not None
    return {
        "status": connection.status if connection.bot_id else "not_connected",
        "failure_code": connection.failure_code or None,
        "bot": {
            "name": connection.bot_name,
            "username": connection.bot_username,
            "token_hint": (connection.token_hint or None) if manages else None,
        }
        if present
        else None,
        "channel": {
            "id": str(connection.channel_id),
            "title": connection.channel_title,
            "username": connection.channel_username or None,
        }
        if connection.channel_id
        else None,
        "verified_at": connection.verified_at,
        "checked_at": connection.checked_at,
        "last_published_at": last.published_at if last else None,
        "scheduled_count": sent.filter(status=PublicationStatus.SCHEDULED).count(),
        "sending_enabled": telegram.sending_allowed(),
        "preferences": {
            "days": connection.preferred_days,
            "window_from": connection.window_from,
            "window_to": connection.window_to,
        },
    }


def _response(request, product_id):
    return Response(serializers.TelegramSerializer(_data(product_for(request, product_id))).data)


def _schema(request, errors=None, **codes):
    return {
        "request": request,
        "responses": {200: serializers.TelegramSerializer},
        "errors": errors or write_errors(**codes),
        "tags": TAGS,
    }


class _Write(APIView):
    """Owners and admins: checked here first, and again by the service."""

    def input(self, request, product_id, serializer=None):
        product_for(request, product_id, "integrations.manage")
        return validated(serializer, request.data) if serializer else None


class TelegramView(APIView):
    @endpoint(responses={200: serializers.TelegramSerializer}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id):
        return _response(request, product_id)


@method_decorator(sensitive_post_parameters("token"), name="dispatch")
class TokenView(_Write):
    @endpoint(
        **_schema(
            serializers.BotTokenSerializer,
            **{**_CONNECT, "c409": "version_conflict, new_bot_cannot_post"},
        )
    )
    def put(self, request, product_id):
        data = self.input(request, product_id, serializers.BotTokenSerializer)
        services.save_token(
            request.user, product_id, ip=client_ip_or_none(request), token=data["token"]
        )
        return _response(request, product_id)


class ChannelView(_Write):
    @endpoint(
        **_schema(
            serializers.ChannelInputSerializer,
            **{
                **_CONNECT,
                "c409": "bot_not_connected, token_unreadable, version_conflict, cannot_post, "
                "approvals_would_end, publication_in_progress",
            },
        )
    )
    def put(self, request, product_id):
        data = self.input(request, product_id, serializers.ChannelInputSerializer)
        services.save_channel(request.user, product_id, ip=client_ip_or_none(request), **data)
        return _response(request, product_id)


class VerifyView(_Write):
    @endpoint(**_schema(None, c409="bot_not_connected, token_unreadable"))
    def post(self, request, product_id):
        self.input(request, product_id)
        services.verify(request.user, product_id, ip=client_ip_or_none(request))
        return _response(request, product_id)


class TestPostView(_Write):
    @endpoint(
        request=None,
        responses={200: serializers.TestPostSerializer},
        errors=write_errors(
            c409="channel_not_connected, agent_paused, sending_disabled", c429="throttled"
        ),
        tags=TAGS,
    )
    def post(self, request, product_id):
        self.input(request, product_id)
        result = services.test_post(request.user, product_id, ip=client_ip_or_none(request))
        return Response(serializers.TestPostSerializer(result).data)


class PreferencesView(_Write):
    @endpoint(**_schema(serializers.TelegramPreferencesSerializer, c409="bot_not_connected"))
    def put(self, request, product_id):
        data = self.input(request, product_id, serializers.TelegramPreferencesSerializer)
        services.save_preferences(request.user, product_id, ip=client_ip_or_none(request), **data)
        return _response(request, product_id)


class DisconnectView(_Write):
    @endpoint(
        **_schema(
            serializers.DisconnectSerializer,
            c409="bot_not_connected, publication_in_progress",
        )
    )
    def post(self, request, product_id):
        data = self.input(request, product_id, serializers.DisconnectSerializer)
        services.disconnect(request.user, product_id, ip=client_ip_or_none(request), **data)
        return _response(request, product_id)


class ActivityView(generics.ListAPIView):
    serializer_class = AuditEventSerializer

    def get_queryset(self):
        product = product_for(self.request, self.kwargs["product_id"])
        filters = validated(serializers.ActivityFilterSerializer, self.request.query_params)
        events = selectors.activity(product, **filters)
        # What was published is everyone's to see; who connected and changed what is not.
        if not has_permission(product.membership.role, "integrations.manage"):
            events = events.filter(selectors.KINDS["publications"])
        return events

    def get_serializer_context(self):
        # One product, checked above: nothing in its events is hidden from this person.
        return {**super().get_serializer_context(), "visible_products": None}

    @endpoint(
        responses={200: AuditEventSerializer(many=True)},
        errors={**READ_ERRORS, 400: "validation_error"},
        parameters=[serializers.ActivityFilterSerializer],
        tags=TAGS,
    )
    def get(self, request, product_id):
        return super().get(request)


def _membership(request, workspace_id):
    return get_workspace_or_404(request.user, workspace_id).membership


class HealthView(APIView):
    @endpoint(responses={200: serializers.HealthSerializer}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, workspace_id):
        data = selectors.health(_membership(request, workspace_id))
        return Response(serializers.HealthSerializer(data).data)


class HealthCheckView(APIView):
    @endpoint(
        request=None,
        responses={202: serializers.HealthCheckSerializer},
        errors=write_errors(c429="throttled"),
        tags=TAGS,
    )
    def post(self, request, workspace_id):
        membership = _membership(request, workspace_id)
        require(membership, "integrations.manage")
        queued = services.check_all(membership)
        return Response({"queued": queued}, status=status.HTTP_202_ACCEPTED)
