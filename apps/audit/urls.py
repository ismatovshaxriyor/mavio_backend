from django.urls import path

from apps.audit import views

urlpatterns = [
    path("workspaces/<uuid:workspace_id>/audit", views.AuditListView.as_view()),
]
