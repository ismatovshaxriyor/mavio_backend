from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.serializers import TokenSerializer
from apps.core.client_ip import client_ip_or_none
from apps.core.idempotency import idempotent
from apps.core.schema import IDEMPOTENCY_KEY, endpoint
from apps.workspaces import selectors, serializers, services
from apps.workspaces.access import get_workspace_or_404, require

READ_ERRORS = {401: "not_authenticated", 403: "email_not_verified", 404: "not_found"}
WRITE_ERRORS = {
    400: "validation_error",
    401: "not_authenticated",
    403: "permission_denied, email_not_verified, csrf_failed",
    404: "not_found",
}


def _data(serializer_class, data, **kwargs):
    serializer = serializer_class(data=data, **kwargs)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _membership(request, workspace_id, permission="workspace.view"):
    membership = get_workspace_or_404(request.user, workspace_id).membership
    require(membership, permission)
    return membership


def _workspace_response(membership, **kwargs):
    return Response(serializers.WorkspaceSerializer(membership).data, **kwargs)


class WorkspaceListView(generics.ListAPIView):
    serializer_class = serializers.WorkspaceSerializer

    def get_queryset(self):
        return selectors.memberships_of(self.request.user)

    @endpoint(
        responses={200: serializers.WorkspaceSerializer(many=True)},
        errors={401: "not_authenticated", 403: "email_not_verified"},
        tags=["workspaces"],
    )
    def get(self, request):
        return super().get(request)

    @endpoint(
        request=serializers.WorkspaceWriteSerializer,
        responses={201: serializers.WorkspaceSerializer},
        errors={
            400: "validation_error",
            401: "not_authenticated",
            403: "email_not_verified, csrf_failed",
            409: "idempotency_conflict",
        },
        parameters=[IDEMPOTENCY_KEY],
        tags=["workspaces"],
    )
    def post(self, request):
        def create():
            data = _data(serializers.WorkspaceWriteSerializer, request.data)
            membership = services.create_workspace(
                request.user, ip=client_ip_or_none(request), **data
            )
            return _workspace_response(membership, status=status.HTTP_201_CREATED)

        return idempotent(request, create)


class WorkspaceDetailView(APIView):
    @endpoint(
        responses={200: serializers.WorkspaceSerializer},
        errors=READ_ERRORS,
        tags=["workspaces"],
    )
    def get(self, request, workspace_id):
        return _workspace_response(_membership(request, workspace_id))

    @endpoint(
        request=serializers.WorkspaceWriteSerializer,
        responses={200: serializers.WorkspaceSerializer},
        errors=WRITE_ERRORS,
        tags=["workspaces"],
    )
    def patch(self, request, workspace_id):
        _membership(request, workspace_id, "workspace.manage")
        data = _data(serializers.WorkspaceWriteSerializer, request.data, partial=True)
        membership = services.update_workspace(
            request.user, workspace_id, ip=client_ip_or_none(request), **data
        )
        return _workspace_response(membership)


class TransferOwnershipView(APIView):
    @endpoint(
        request=serializers.TransferOwnershipSerializer,
        responses={200: serializers.WorkspaceSerializer},
        errors={
            **WRITE_ERRORS,
            400: "validation_error, invalid_password",
            429: "throttled",
            503: "service_unavailable",
        },
        tags=["workspaces"],
    )
    def post(self, request, workspace_id):
        _membership(request, workspace_id, "ownership.transfer")
        data = _data(serializers.TransferOwnershipSerializer, request.data)
        membership = services.transfer_ownership(
            request.user, workspace_id, ip=client_ip_or_none(request), **data
        )
        return _workspace_response(membership)


class LeaveView(APIView):
    @endpoint(
        request=None,
        responses={204: None},
        errors={
            401: "not_authenticated",
            403: "email_not_verified, csrf_failed",
            404: "not_found",
            409: "owner_cannot_leave",
        },
        tags=["members"],
    )
    def post(self, request, workspace_id):
        services.leave(request.user, workspace_id, ip=client_ip_or_none(request))
        return Response(status=status.HTTP_204_NO_CONTENT)


class MemberListView(generics.ListAPIView):
    serializer_class = serializers.MemberSerializer

    def get_queryset(self):
        self.viewer = _membership(self.request, self.kwargs["workspace_id"])
        return selectors.members(self.viewer.workspace_id)

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "viewer": self.viewer}

    @endpoint(
        responses={200: serializers.MemberSerializer(many=True)},
        errors=READ_ERRORS,
        tags=["members"],
    )
    def get(self, request, workspace_id):
        return super().get(request)


def _member_response(viewer, member_id):
    member = generics.get_object_or_404(selectors.members(viewer.workspace_id), pk=member_id)
    return Response(serializers.MemberSerializer(member, context={"viewer": viewer}).data)


class MemberDetailView(APIView):
    @endpoint(responses={200: serializers.MemberSerializer}, errors=READ_ERRORS, tags=["members"])
    def get(self, request, workspace_id, member_id):
        return _member_response(_membership(request, workspace_id), member_id)

    @endpoint(
        request=serializers.MemberUpdateSerializer,
        responses={200: serializers.MemberSerializer},
        errors={
            **WRITE_ERRORS,
            403: "permission_denied, cannot_modify_self, owner_protected, email_not_verified, "
            "csrf_failed",
        },
        tags=["members"],
    )
    def patch(self, request, workspace_id, member_id):
        _membership(request, workspace_id, "members.manage")
        data = _data(serializers.MemberUpdateSerializer, request.data)
        actor, member = services.update_member(
            request.user, workspace_id, member_id, ip=client_ip_or_none(request), **data
        )
        return _member_response(actor, member.pk)

    @endpoint(
        request=None,
        responses={204: None},
        errors={
            401: "not_authenticated",
            403: "permission_denied, cannot_modify_self, owner_protected, email_not_verified, "
            "csrf_failed",
            404: "not_found",
        },
        tags=["members"],
    )
    def delete(self, request, workspace_id, member_id):
        services.remove_member(request.user, workspace_id, member_id, ip=client_ip_or_none(request))
        return Response(status=status.HTTP_204_NO_CONTENT)


def _invitation_response(actor, invitation, **kwargs):
    context = {"viewer": actor}
    return Response(serializers.InvitationSerializer(invitation, context=context).data, **kwargs)


class InvitationListView(generics.ListAPIView):
    serializer_class = serializers.InvitationSerializer

    def get_queryset(self):
        self.viewer = _membership(self.request, self.kwargs["workspace_id"], "members.manage")
        filters = _data(serializers.InvitationFilterSerializer, self.request.query_params)
        return selectors.invitations(self.viewer.workspace_id, filters.get("status"))

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "viewer": self.viewer}

    @endpoint(
        responses={200: serializers.InvitationSerializer(many=True)},
        errors={
            **READ_ERRORS,
            400: "validation_error",
            403: "permission_denied, email_not_verified",
        },
        parameters=[serializers.InvitationFilterSerializer],
        tags=["invitations"],
    )
    def get(self, request, workspace_id):
        return super().get(request)

    @endpoint(
        request=serializers.InvitationCreateSerializer,
        responses={201: serializers.InvitationSerializer},
        errors={
            **WRITE_ERRORS,
            409: "already_member, invitation_pending, idempotency_conflict",
            429: "throttled",
            503: "service_unavailable",
        },
        parameters=[IDEMPOTENCY_KEY],
        tags=["invitations"],
    )
    def post(self, request, workspace_id):
        _membership(request, workspace_id, "members.manage")

        def create():
            data = _data(serializers.InvitationCreateSerializer, request.data)
            actor, invitation = services.invite(
                request.user, workspace_id, ip=client_ip_or_none(request), **data
            )
            return _invitation_response(actor, invitation, status=status.HTTP_201_CREATED)

        return idempotent(request, create)


class InvitationResendView(APIView):
    @endpoint(
        request=None,
        responses={200: serializers.InvitationSerializer},
        errors={
            **WRITE_ERRORS,
            409: "invitation_not_pending, invitation_pending, already_member",
            429: "throttled",
            503: "service_unavailable",
        },
        tags=["invitations"],
    )
    def post(self, request, workspace_id, invitation_id):
        actor, invitation = services.resend_invitation(
            request.user, workspace_id, invitation_id, ip=client_ip_or_none(request)
        )
        return _invitation_response(actor, invitation)


class InvitationRevokeView(APIView):
    @endpoint(
        request=None,
        responses={200: serializers.InvitationSerializer},
        errors={**WRITE_ERRORS, 409: "invitation_not_pending"},
        tags=["invitations"],
    )
    def post(self, request, workspace_id, invitation_id):
        actor, invitation = services.revoke_invitation(
            request.user, workspace_id, invitation_id, ip=client_ip_or_none(request)
        )
        return _invitation_response(actor, invitation)


class MyInvitationListView(generics.ListAPIView):
    serializer_class = serializers.MyInvitationSerializer

    def get_queryset(self):
        return selectors.invitations_for(self.request.user)

    @endpoint(
        responses={200: serializers.MyInvitationSerializer(many=True)},
        errors={401: "not_authenticated", 403: "email_not_verified"},
        tags=["invitations"],
    )
    def get(self, request):
        return super().get(request)


ACCEPT_CONFLICTS = "invitation_expired, invitation_not_pending, already_member"


class AcceptInvitationView(APIView):
    @endpoint(
        request=None,
        responses={200: serializers.WorkspaceSerializer},
        errors={
            401: "not_authenticated",
            403: "email_not_verified, csrf_failed",
            404: "not_found",
            409: ACCEPT_CONFLICTS,
        },
        tags=["invitations"],
    )
    def post(self, request, invitation_id):
        membership = services.accept_invitation(
            request.user, invitation_id, ip=client_ip_or_none(request)
        )
        return _workspace_response(membership)


class AcceptInvitationTokenView(APIView):
    @endpoint(
        request=TokenSerializer,
        responses={200: serializers.WorkspaceSerializer},
        errors={
            400: "validation_error, invalid_token",
            401: "not_authenticated",
            403: "invitation_email_mismatch, email_not_verified, csrf_failed",
            409: ACCEPT_CONFLICTS,
        },
        tags=["invitations"],
        operation_id="invitations_accept_by_token",
    )
    def post(self, request):
        data = _data(TokenSerializer, request.data)
        membership = services.accept_invitation_token(
            request.user, ip=client_ip_or_none(request), **data
        )
        return _workspace_response(membership)
