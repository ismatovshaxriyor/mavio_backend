from django.urls import path

from apps.publishing import views

P = "products/<uuid:product_id>"
ONE = f"{P}/publications/<uuid:publication_id>"

urlpatterns = [
    path(f"{P}/publications", views.PublicationListView.as_view()),
    path(ONE, views.PublicationView.as_view()),
    path(f"{ONE}/retry", views.RetryView.as_view()),
    path(f"{ONE}/mark-published", views.MarkPublishedView.as_view()),
    path(f"{ONE}/confirm-not-sent", views.ConfirmNotSentView.as_view()),
    path(f"{P}/content/<uuid:content_id>/publish", views.PublishView.as_view()),
    path(f"{P}/agent/resume-preview", views.ResumePreviewView.as_view()),
]
