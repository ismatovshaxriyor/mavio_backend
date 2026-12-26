from django.urls import path

from apps.workspaces import views

W = "workspaces/<uuid:workspace_id>"

urlpatterns = [
    path("workspaces", views.WorkspaceListView.as_view()),
    path(W, views.WorkspaceDetailView.as_view()),
    path(f"{W}/transfer-ownership", views.TransferOwnershipView.as_view()),
    path(f"{W}/leave", views.LeaveView.as_view()),
    path(f"{W}/members", views.MemberListView.as_view()),
    path(f"{W}/members/<uuid:member_id>", views.MemberDetailView.as_view()),
    path(f"{W}/invitations", views.InvitationListView.as_view()),
    path(f"{W}/invitations/<uuid:invitation_id>/resend", views.InvitationResendView.as_view()),
    path(f"{W}/invitations/<uuid:invitation_id>/revoke", views.InvitationRevokeView.as_view()),
    path("invitations", views.MyInvitationListView.as_view()),
    path("invitations/accept", views.AcceptInvitationTokenView.as_view()),
    path("invitations/<uuid:invitation_id>/accept", views.AcceptInvitationView.as_view()),
]
