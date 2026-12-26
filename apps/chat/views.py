from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.chat import selectors, serializers, services
from apps.core.client_ip import client_ip_or_none
from apps.core.idempotency import idempotent
from apps.core.pagination import CursorPagination
from apps.core.schema import IDEMPOTENCY_KEY, endpoint
from apps.products.api import READ_ERRORS, product_for, validated, write_errors

TAGS = ["chat"]
_CONVERSATION = serializers.ConversationSerializer
_USE = services.PERMISSION


class HistoryPagination(CursorPagination):
    ordering = ("-last_message_at", "-id")


class MessagePagination(CursorPagination):
    ordering = ("-number",)


def _page(request, view, pagination, queryset, serializer, **context):
    paginator = pagination()
    page = paginator.paginate_queryset(queryset, request, view=view)
    return paginator.get_paginated_response(serializer(page, many=True, context=context).data)


def _conversation(request, product_id, conversation_id, permission="workspace.view"):
    product = product_for(request, product_id, permission)
    return selectors.conversation(request.user, product, conversation_id)


class ConversationListView(APIView):
    serializer_class = _CONVERSATION
    pagination_class = HistoryPagination

    @endpoint(
        responses={200: _CONVERSATION(many=True)},
        errors=READ_ERRORS,
        parameters=[serializers.HistorySearchSerializer],
        tags=TAGS,
    )
    def get(self, request, product_id):
        product = product_for(request, product_id)
        query = validated(serializers.HistorySearchSerializer, request.query_params)
        found = selectors.conversations(request.user, product, query.get("q", ""))
        return _page(request, self, HistoryPagination, found, _CONVERSATION)

    @endpoint(
        request=None,
        responses={201: _CONVERSATION},
        errors=write_errors(c429="throttled"),
        tags=TAGS,
    )
    def post(self, request, product_id):
        product_for(request, product_id, _USE)
        made = services.create(request.user, product_id)
        return Response(_CONVERSATION(made).data, status=status.HTTP_201_CREATED)


class ConversationView(APIView):
    @endpoint(responses={200: _CONVERSATION}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, product_id, conversation_id):
        return Response(_CONVERSATION(_conversation(request, product_id, conversation_id)).data)

    @endpoint(
        request=serializers.RenameSerializer,
        responses={200: _CONVERSATION},
        errors=write_errors(),
        tags=TAGS,
    )
    def patch(self, request, product_id, conversation_id):
        product_for(request, product_id, _USE)
        data = validated(serializers.RenameSerializer, request.data)
        services.rename(request.user, product_id, conversation_id, **data)
        return self.get(request, product_id, conversation_id)

    @endpoint(request=None, responses={204: None}, errors=write_errors(), tags=TAGS)
    def delete(self, request, product_id, conversation_id):
        product_for(request, product_id, _USE)
        services.delete(request.user, product_id, conversation_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MessageListView(APIView):
    serializer_class = serializers.MessageSerializer
    pagination_class = MessagePagination

    @endpoint(
        responses={200: serializers.MessageSerializer(many=True)}, errors=READ_ERRORS, tags=TAGS
    )
    def get(self, request, product_id, conversation_id):
        conversation = _conversation(request, product_id, conversation_id)
        return _page(
            request,
            self,
            MessagePagination,
            conversation.messages.select_related("run").prefetch_related("proposals"),
            serializers.MessageSerializer,
            product=conversation.product,
        )

    @endpoint(
        request=serializers.SendSerializer,
        responses={202: serializers.SentSerializer},
        errors=write_errors(
            c402="ai_budget_exceeded",
            c409="turn_in_progress, agent_paused",
            c429="throttled",
            c503="ai_not_configured, service_unavailable",
        ),
        parameters=[IDEMPOTENCY_KEY],
        tags=TAGS,
    )
    def post(self, request, product_id, conversation_id):
        product = _conversation(request, product_id, conversation_id, _USE).product
        data = validated(serializers.SendSerializer, request.data)

        def send():
            asked, reply = services.send(request.user, product_id, conversation_id, **data)
            body = {"run_id": reply.run_id, "message": asked, "reply": reply}
            return Response(
                serializers.SentSerializer(body, context={"product": product}).data,
                status=status.HTTP_202_ACCEPTED,
            )

        return idempotent(request, send)


class StopView(APIView):
    @endpoint(request=None, responses={204: None}, errors=write_errors(), tags=TAGS)
    def post(self, request, product_id, conversation_id):
        product_for(request, product_id, _USE)
        services.stop(request.user, product_id, conversation_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


def _card_response(user, proposal_id):
    card = selectors.proposal(user, proposal_id)
    context = {"product": card.product}
    return Response(serializers.ProposalSerializer(card, context=context).data)


_CONFIRM_CODES = (
    "proposal_stale, proposal_dismissed, agent_paused, run_in_progress, product_archived, "
    "version_conflict, post_published, publication_in_progress, publication_uncertain, "
    "task_limit_reached, content_limit_reached"
)


class ProposalView(APIView):
    @endpoint(responses={200: serializers.ProposalSerializer}, errors=READ_ERRORS, tags=TAGS)
    def get(self, request, proposal_id):
        return _card_response(request.user, proposal_id)


class ConfirmView(APIView):
    @endpoint(
        request=serializers.ConfirmSerializer,
        responses={200: serializers.ProposalSerializer},
        errors=write_errors(
            c402="ai_budget_exceeded",
            c409=_CONFIRM_CODES,
            c429="throttled",
            c503="ai_not_configured, service_unavailable",
        ),
        tags=TAGS,
    )
    def post(self, request, proposal_id):
        selectors.proposal(request.user, proposal_id)
        data = validated(serializers.ConfirmSerializer, request.data)
        services.confirm(
            request.user, proposal_id, fields=data["fields"], ip=client_ip_or_none(request)
        )
        return _card_response(request.user, proposal_id)


class DismissView(APIView):
    @endpoint(
        request=None,
        responses={200: serializers.ProposalSerializer},
        errors=write_errors(c409="proposal_confirmed"),
        tags=TAGS,
    )
    def post(self, request, proposal_id):
        services.dismiss(request.user, proposal_id)
        return _card_response(request.user, proposal_id)


class SearchView(APIView):
    @endpoint(
        responses={200: serializers.SearchResultsSerializer},
        errors=READ_ERRORS,
        parameters=[serializers.SearchSerializer],
        tags=TAGS,
    )
    def get(self, request, product_id):
        product = product_for(request, product_id)
        query = validated(serializers.SearchSerializer, request.query_params)
        results = selectors.search(product, query.get("q", "").strip(), query.get("type"))
        return Response(serializers.SearchResultsSerializer({"results": results}).data)
