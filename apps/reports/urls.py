from django.urls import path

from apps.reports import views

P = "products/<uuid:product_id>"

urlpatterns = [
    path(f"{P}/goals", views.GoalListView.as_view()),
    path(f"{P}/goals/<uuid:goal_id>", views.GoalDetailView.as_view()),
]
