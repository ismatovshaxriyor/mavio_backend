from django.urls import path

from apps.products import views

P = "products/<uuid:product_id>"

urlpatterns = [
    path("workspaces/<uuid:workspace_id>/products", views.ProductListView.as_view()),
    path(P, views.ProductDetailView.as_view()),
    path(f"{P}/archive", views.ProductArchiveView.as_view()),
    path(f"{P}/restore", views.ProductRestoreView.as_view()),
    path(f"{P}/icon", views.ProductIconView.as_view()),
    path(f"{P}/onboarding", views.OnboardingView.as_view()),
    path(f"{P}/onboarding/finish", views.OnboardingFinishView.as_view()),
]
