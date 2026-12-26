from rest_framework import permissions, status

from apps.core.errors import APIError


class IsEmailVerified(permissions.BasePermission):
    """A default permission: views for unverified users must opt out of it."""

    def has_permission(self, request, view):
        if request.user.is_authenticated and request.user.email_verified_at is None:
            raise APIError(
                "email_not_verified",
                "Verify your email address to continue.",
                status.HTTP_403_FORBIDDEN,
            )
        return True
