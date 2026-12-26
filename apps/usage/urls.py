from django.urls import path

from apps.usage import views

W = "workspaces/<uuid:workspace_id>"

urlpatterns = [
    path(f"{W}/usage", views.UsageView.as_view()),
    path(f"{W}/usage/products", views.UsageProductsView.as_view()),
    path(f"{W}/usage/records", views.UsageRecordListView.as_view()),
    path(f"{W}/budget", views.BudgetView.as_view()),
    path(f"{W}/billing", views.BillingView.as_view()),
]
