from django.urls import path

from apps.reports import views

P = "products/<uuid:product_id>"
G = f"{P}/goals/<uuid:goal_id>"
R = f"{P}/weekly-reports/<uuid:report_id>"

urlpatterns = [
    path(f"{P}/overview", views.ProductHomeView.as_view()),
    path("workspaces/<uuid:workspace_id>/overview", views.WorkspaceHomeView.as_view()),
    path(f"{P}/goals", views.GoalListView.as_view()),
    path(f"{P}/goals/<uuid:goal_id>", views.GoalDetailView.as_view()),
    path(f"{G}/kpi-entries", views.EntryListView.as_view()),
    path(f"{G}/kpi-entries/<uuid:entry_id>", views.EntryView.as_view()),
    path(f"{P}/reports/overview", views.OverviewView.as_view()),
    path(f"{P}/reports/content", views.ContentReportView.as_view()),
    path(f"{P}/reports/execution", views.ExecutionView.as_view()),
    path(f"{P}/weekly-reports", views.WeeklyReportListView.as_view()),
    path(f"{R}", views.WeeklyReportView.as_view()),
    path(f"{R}/export.csv", views.ExportView.as_view()),
    path(f"{R}/insights", views.InsightsView.as_view()),
    path(f"{P}/recommendations", views.RecommendationListView.as_view()),
    path("recommendations/<uuid:recommendation_id>/take", views.TakeView.as_view()),
    path(
        "recommendations/<uuid:recommendation_id>/dismiss",
        views.DismissRecommendationView.as_view(),
    ),
    path("workspaces/<uuid:workspace_id>/performance", views.PerformanceView.as_view()),
]
