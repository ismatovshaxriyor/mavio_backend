from django.urls import path

from apps.strategy import views

S = "products/<uuid:product_id>/strategies"
V = f"{S}/versions/<uuid:version_id>"
G = f"{V}/suggestions/<uuid:suggestion_id>"

urlpatterns = [
    path(f"{S}/readiness", views.ReadinessView.as_view()),
    path(f"{S}/current", views.CurrentView.as_view()),
    path(f"{S}/generate", views.GenerateView.as_view()),
    path(f"{S}/versions", views.VersionListView.as_view()),
    path(V, views.VersionView.as_view()),
    path(f"{V}/draft", views.CopyView.as_view()),
    path(f"{V}/compare/<uuid:other_id>", views.CompareView.as_view()),
    path(f"{V}/sections/<slug:section>", views.SectionView.as_view()),
    path(f"{V}/revise-section", views.ReviseView.as_view()),
    path(G, views.SuggestionView.as_view()),
    path(f"{G}/accept", views.AcceptView.as_view()),
    path(f"{G}/discard", views.DiscardView.as_view()),
    path(f"{V}/approve", views.ApproveView.as_view()),
    path(f"{V}/reject", views.RejectView.as_view()),
]
