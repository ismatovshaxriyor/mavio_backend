from django.urls import path

from apps.accounts import views

urlpatterns = [
    path("auth/csrf", views.CSRFView.as_view()),
    path("auth/register", views.RegisterView.as_view()),
    path("auth/login", views.LoginView.as_view()),
    path("auth/logout", views.LogoutView.as_view()),
    path("auth/verify-email", views.VerifyEmailView.as_view()),
    path("auth/resend-verification", views.ResendVerificationView.as_view()),
    path("auth/forgot-password", views.ForgotPasswordView.as_view()),
    path("auth/reset-password", views.ResetPasswordView.as_view()),
    path("auth/confirm-email-change", views.ConfirmEmailChangeView.as_view()),
    path("me", views.MeView.as_view()),
    path("me/password", views.ChangePasswordView.as_view()),
    path("me/email", views.ChangeEmailView.as_view()),
    path("me/sessions", views.SessionListView.as_view()),
    path("me/sessions/revoke-others", views.RevokeOtherSessionsView.as_view()),
    path("me/sessions/<uuid:session_id>", views.SessionDetailView.as_view()),
]
