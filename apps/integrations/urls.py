from django.urls import path

from apps.integrations import views

T = "products/<uuid:product_id>/integrations/telegram"

urlpatterns = [
    path(T, views.TelegramView.as_view()),
    path(f"{T}/token", views.TokenView.as_view()),
    path(f"{T}/channel", views.ChannelView.as_view()),
    path(f"{T}/verify", views.VerifyView.as_view()),
    path(f"{T}/test-post", views.TestPostView.as_view()),
    path(f"{T}/preferences", views.PreferencesView.as_view()),
    path(f"{T}/disconnect", views.DisconnectView.as_view()),
    path(f"{T}/activity", views.ActivityView.as_view()),
]
