from django.urls import path

from apps.tracking import views

P = "products/<uuid:product_id>"

urlpatterns = [
    path(f"{P}/tracking", views.TrackingView.as_view()),
    path(f"{P}/tracking/test", views.TrackingTestView.as_view()),
    path(f"{P}/links", views.LinkListView.as_view()),
    path(f"{P}/links/<uuid:link_id>", views.LinkView.as_view()),
]
