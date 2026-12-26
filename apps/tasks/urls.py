from django.urls import path

from apps.tasks import views

P = "products/<uuid:product_id>"
T = f"{P}/tasks/<uuid:task_id>"

urlpatterns = [
    path(f"{P}/tasks", views.TaskListView.as_view()),
    path(f"{P}/tasks/summary", views.SummaryView.as_view()),
    path(T, views.TaskView.as_view()),
    path(f"{T}/schedule", views.ScheduleView.as_view()),
    path(f"{T}/approve", views.ApproveView.as_view()),
    path(f"{T}/start", views.StartView.as_view()),
    path(f"{T}/complete", views.CompleteView.as_view()),
    path(f"{T}/fail", views.FailView.as_view()),
    path(f"{T}/retry", views.RetryView.as_view()),
    path(f"{T}/cancel-impact", views.CancelImpactView.as_view()),
    path(f"{T}/cancel", views.CancelView.as_view()),
    path(f"{P}/calendar", views.CalendarView.as_view()),
]
