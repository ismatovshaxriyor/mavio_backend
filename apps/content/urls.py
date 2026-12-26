from django.urls import path

from apps.content import views

C = "products/<uuid:product_id>/content"
ONE = f"{C}/<uuid:content_id>"
V = f"{ONE}/versions/<int:number>"
S = f"{ONE}/suggestions/<uuid:revision_id>"
P = f"{ONE}/image-proposals/<uuid:picture_id>"

urlpatterns = [
    path(C, views.ContentListView.as_view()),
    path(f"{C}/generate", views.GenerateView.as_view()),
    path(f"{C}/summary", views.SummaryView.as_view()),
    path(f"{ONE}/submit", views.SubmitView.as_view()),
    path(f"{ONE}/fact-check", views.FactCheckView.as_view()),
    path(f"{ONE}/withdraw", views.WithdrawView.as_view()),
    path(f"{ONE}/approve", views.ApproveView.as_view()),
    path(f"{ONE}/request-changes", views.RequestChangesView.as_view()),
    path(f"{ONE}/schedule", views.ScheduleView.as_view()),
    path(f"{ONE}/unschedule", views.UnscheduleView.as_view()),
    path(ONE, views.ContentView.as_view()),
    path(f"{ONE}/versions", views.VersionListView.as_view()),
    path(V, views.VersionView.as_view()),
    path(f"{V}/compare/<int:other_number>", views.CompareView.as_view()),
    path(f"{V}/checks", views.ChecksView.as_view()),
    path(f"{V}/checks/acknowledge", views.AcknowledgeView.as_view()),
    path(f"{V}/image", views.VersionImageView.as_view()),
    path(f"{ONE}/image", views.ImageView.as_view()),
    path(f"{ONE}/image-proposals", views.ImageProposalListView.as_view()),
    path(P, views.ImageProposalView.as_view()),
    path(f"{P}/image", views.ImageProposalImageView.as_view()),
    path(f"{P}/accept", views.ImageProposalAcceptView.as_view()),
    path(f"{P}/dismiss", views.ImageProposalDismissView.as_view()),
    path(f"{ONE}/track-links", views.TrackLinksView.as_view()),
    path(f"{ONE}/restore", views.RestoreView.as_view()),
    path(f"{ONE}/duplicate", views.DuplicateView.as_view()),
    path(f"{ONE}/revise", views.ReviseView.as_view()),
    path(S, views.SuggestionView.as_view()),
    path(f"{S}/accept", views.AcceptView.as_view()),
    path(f"{S}/discard", views.DiscardView.as_view()),
]
