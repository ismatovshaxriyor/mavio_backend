from django.contrib import admin, auth
from django.http import HttpResponse
from django.middleware.csrf import get_token
from rest_framework import generics, status
from rest_framework.exceptions import Throttled
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts import serializers, services, sessions
from apps.accounts.managers import UserManager
from apps.core.authentication import CSRFProtectedMixin
from apps.core.errors import APIError
from apps.core.schema import endpoint

CHECK_EMAIL = {"detail": "Check your email to continue."}


def _valid(serializer_class, request):
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


class PublicView(CSRFProtectedMixin, APIView):
    permission_classes = [AllowAny]


class AccountView(APIView):
    """Signed in, verified or not."""

    permission_classes = [IsAuthenticated]


class CSRFView(PublicView):
    @endpoint(responses={200: serializers.CSRFSerializer}, tags=["auth"], auth=[])
    def get(self, request):
        return Response({"csrf_token": get_token(request)})


class RegisterView(PublicView):
    @endpoint(
        request=serializers.RegisterSerializer,
        responses={202: serializers.DetailSerializer},
        errors={
            400: "validation_error",
            403: "csrf_failed",
            429: "throttled",
            503: "service_unavailable",
        },
        tags=["auth"],
    )
    def post(self, request):
        services.register(request, **_valid(serializers.RegisterSerializer, request))
        return Response(CHECK_EMAIL, status=status.HTTP_202_ACCEPTED)


class LoginView(PublicView):
    @endpoint(
        request=serializers.LoginSerializer,
        responses={200: serializers.LoginResponseSerializer},
        errors={
            400: "validation_error, invalid_credentials",
            403: "csrf_failed",
            429: "throttled",
            503: "service_unavailable",
        },
        tags=["auth"],
    )
    def post(self, request):
        user = services.login(request, **_valid(serializers.LoginSerializer, request))
        # Signing in rotates the CSRF token, so the client needs the new one.
        return Response(
            {"user": serializers.MeSerializer(user).data, "csrf_token": get_token(request)}
        )


class LogoutView(PublicView):
    @endpoint(request=None, responses={204: None}, errors={403: "csrf_failed"}, tags=["auth"])
    def post(self, request):
        auth.logout(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class VerifyEmailView(PublicView):
    @endpoint(
        request=serializers.AccountLinkSerializer,
        responses={204: None},
        errors={
            400: "validation_error, invalid_token, password_required, invalid_password",
            403: "csrf_failed",
            429: "throttled",
            503: "service_unavailable",
        },
        tags=["auth"],
    )
    def post(self, request):
        services.verify_email(request, **_valid(serializers.AccountLinkSerializer, request))
        return Response(status=status.HTTP_204_NO_CONTENT)


class ResendVerificationView(PublicView):
    @endpoint(
        request=serializers.EmailSerializer,
        responses={202: serializers.DetailSerializer},
        errors={
            400: "validation_error",
            403: "csrf_failed",
            429: "throttled",
            503: "service_unavailable",
        },
        tags=["auth"],
    )
    def post(self, request):
        services.resend_verification(request, **_valid(serializers.EmailSerializer, request))
        return Response(CHECK_EMAIL, status=status.HTTP_202_ACCEPTED)


class ForgotPasswordView(PublicView):
    @endpoint(
        request=serializers.EmailSerializer,
        responses={202: serializers.DetailSerializer},
        errors={
            400: "validation_error",
            403: "csrf_failed",
            429: "throttled",
            503: "service_unavailable",
        },
        tags=["auth"],
    )
    def post(self, request):
        services.forgot_password(request, **_valid(serializers.EmailSerializer, request))
        return Response(CHECK_EMAIL, status=status.HTTP_202_ACCEPTED)


class ResetPasswordView(PublicView):
    @endpoint(
        request=serializers.ResetPasswordSerializer,
        responses={204: None},
        errors={
            400: "validation_error, invalid_token",
            403: "csrf_failed",
            429: "throttled",
            503: "service_unavailable",
        },
        tags=["auth"],
    )
    def post(self, request):
        services.reset_password(request, **_valid(serializers.ResetPasswordSerializer, request))
        return Response(status=status.HTTP_204_NO_CONTENT)


class ConfirmEmailChangeView(PublicView):
    @endpoint(
        request=serializers.AccountLinkSerializer,
        responses={204: None},
        errors={
            400: "validation_error, invalid_token, password_required, invalid_password",
            403: "csrf_failed",
            429: "throttled",
            503: "service_unavailable",
        },
        tags=["auth"],
    )
    def post(self, request):
        services.confirm_email_change(request, **_valid(serializers.AccountLinkSerializer, request))
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(AccountView):
    @endpoint(
        responses={200: serializers.MeSerializer},
        errors={401: "not_authenticated"},
        tags=["me"],
    )
    def get(self, request):
        return Response(serializers.MeSerializer(request.user).data)

    @endpoint(
        request=serializers.MeSerializer,
        responses={200: serializers.MeSerializer},
        errors={400: "validation_error", 401: "not_authenticated", 403: "csrf_failed"},
        tags=["me"],
    )
    def patch(self, request):
        serializer = serializers.MeSerializer(request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        services.update_profile(request.user, **serializer.validated_data)
        return Response(serializers.MeSerializer(request.user).data)


class ChangePasswordView(AccountView):
    @endpoint(
        request=serializers.ChangePasswordSerializer,
        responses={204: None},
        errors={
            400: "validation_error, invalid_password",
            401: "not_authenticated",
            403: "csrf_failed",
            429: "throttled",
            503: "service_unavailable",
        },
        tags=["me"],
    )
    def post(self, request):
        services.change_password(request, **_valid(serializers.ChangePasswordSerializer, request))
        return Response(status=status.HTTP_204_NO_CONTENT)


class ChangeEmailView(AccountView):
    @endpoint(
        request=serializers.ChangeEmailSerializer,
        responses={202: serializers.DetailSerializer},
        errors={
            400: "validation_error, invalid_password",
            401: "not_authenticated",
            403: "csrf_failed",
            429: "throttled",
            503: "service_unavailable",
        },
        tags=["me"],
    )
    def post(self, request):
        data = _valid(serializers.ChangeEmailSerializer, request)
        services.request_email_change(request.user, **data)
        return Response(CHECK_EMAIL, status=status.HTTP_202_ACCEPTED)


class SessionListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = serializers.SessionSerializer

    def get_queryset(self):
        return sessions.active_sessions(self.request.user)

    @endpoint(
        responses={200: serializers.SessionSerializer(many=True)},
        errors={401: "not_authenticated"},
        tags=["me"],
    )
    def get(self, request):
        return super().get(request)


class SessionDetailView(AccountView):
    @endpoint(
        request=None,
        responses={204: None},
        errors={401: "not_authenticated", 403: "csrf_failed", 404: "not_found"},
        tags=["me"],
    )
    def delete(self, request, session_id):
        services.revoke_session(request, session_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class RevokeOtherSessionsView(AccountView):
    @endpoint(
        request=None,
        responses={200: serializers.RevokedSerializer},
        errors={401: "not_authenticated", 403: "csrf_failed"},
        tags=["me"],
    )
    def post(self, request):
        revoked = sessions.revoke_all(request.user, keep_key=request.session.session_key)
        return Response({"revoked": revoked})


def admin_login(request):
    """The Django admin's sign-in page behind the same limits as the API's."""
    if request.method == "POST":
        try:
            services.limit_login(request, UserManager.normalize_email(request.POST.get("username")))
        except Throttled as exc:
            response = HttpResponse("Too many attempts. Try again later.", status=429)
            response["Retry-After"] = str(int(exc.wait))
            return response
        except APIError as exc:
            return HttpResponse(exc.message, status=exc.status_code)
    return admin.site.login(request)
