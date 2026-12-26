from django.urls import path

from apps.notifications import views

N = "workspaces/<uuid:workspace_id>/notifications"

urlpatterns = [
    path(N, views.NotificationListView.as_view()),
    path(f"{N}/unread-count", views.UnreadCountView.as_view()),
    path(f"{N}/read-all", views.MarkAllReadView.as_view()),
    path(f"{N}/preferences", views.PreferencesView.as_view()),
    path(f"{N}/<uuid:notification_id>/read", views.MarkReadView.as_view()),
]
