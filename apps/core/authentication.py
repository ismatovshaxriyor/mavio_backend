from rest_framework import authentication, exceptions, status

from apps.core.errors import APIError


class SessionAuthentication(authentication.SessionAuthentication):
    def authenticate_header(self, request):
        # Without this header DRF answers 403 instead of 401 to anonymous requests.
        return "Session"

    def enforce_csrf(self, request):
        try:
            super().enforce_csrf(request)
        except exceptions.PermissionDenied:
            raise APIError(
                "csrf_failed", "CSRF verification failed.", status.HTTP_403_FORBIDDEN
            ) from None


class CSRFProtectedMixin:
    """DRF checks CSRF only for signed-in users; this also covers anonymous requests."""

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            SessionAuthentication().enforce_csrf(request)
