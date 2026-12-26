from django.urls import path

from apps.agent import views

P = "products/<uuid:product_id>"
R = "runs/<uuid:run_id>"

urlpatterns = [
    path(f"{P}/agent", views.AgentView.as_view()),
    path(f"{P}/agent/pause", views.PauseView.as_view()),
    path(f"{P}/agent/resume", views.ResumeView.as_view()),
    path(f"{P}/agent/controls", views.ControlsView.as_view()),
    path(f"{P}/agent/preferences", views.PreferencesView.as_view()),
    path(f"{P}/analysis", views.AnalysisView.as_view()),
    path(f"{P}/runs", views.RunListView.as_view()),
    path(R, views.RunDetailView.as_view()),
    path(f"{R}/cancel", views.RunCancelView.as_view()),
    path(f"{R}/retry", views.RunRetryView.as_view()),
    path(f"{R}/events", views.RunEventsView.as_view()),
    path("workspaces/<uuid:workspace_id>/agent-activity", views.ActivityView.as_view()),
]
