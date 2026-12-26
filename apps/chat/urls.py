from django.urls import path

from apps.chat import views

P = "products/<uuid:product_id>"
C = f"{P}/conversations/<uuid:conversation_id>"

urlpatterns = [
    path(f"{P}/conversations", views.ConversationListView.as_view()),
    path(C, views.ConversationView.as_view()),
    path(f"{C}/messages", views.MessageListView.as_view()),
    path(f"{C}/stop", views.StopView.as_view()),
    path(f"{P}/search", views.SearchView.as_view()),
    path("proposals/<uuid:proposal_id>", views.ProposalView.as_view()),
    path("proposals/<uuid:proposal_id>/confirm", views.ConfirmView.as_view()),
    path("proposals/<uuid:proposal_id>/dismiss", views.DismissView.as_view()),
]
