"""Every API error has one shape: {"error": {"code", "message", "details"}}."""

import logging

from django.core.exceptions import PermissionDenied, SuspiciousOperation
from django.http import Http404, JsonResponse
from django.views import defaults
from django.views.decorators.csrf import csrf_exempt
from rest_framework import exceptions, status
from rest_framework.response import Response

logger = logging.getLogger(__name__)

SERVER_ERROR_MESSAGE = "An unexpected error occurred."
NOT_FOUND_MESSAGE = "Not found."


class APIError(exceptions.APIException):
    """Domain error with a stable machine-readable code that clients can branch on."""

    def __init__(self, code, message, status_code=status.HTTP_400_BAD_REQUEST, details=None):
        super().__init__(detail=message, code=code)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details


def error_body(code, message, details=None):
    return {"error": {"code": code, "message": message, "details": details}}


def exception_handler(exc, context):
    # Imported late: rest_framework.views loads the authentication class, which imports APIError.
    from rest_framework.views import exception_handler as drf_exception_handler
    from rest_framework.views import set_rollback

    if isinstance(exc, Http404):
        exc = exceptions.NotFound()
    elif isinstance(exc, PermissionDenied):
        exc = exceptions.PermissionDenied()
    elif isinstance(exc, SuspiciousOperation):
        logger.warning("Suspicious request rejected", exc_info=exc)
        exc = APIError("bad_request", "Bad request.")

    response = drf_exception_handler(exc, context)
    if response is None:
        set_rollback()
        logger.error("Unhandled exception", exc_info=exc)
        return Response(
            error_body("server_error", SERVER_ERROR_MESSAGE),
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    details = None
    if isinstance(exc, APIError):
        code, message, details = exc.code, exc.message, exc.details
    elif isinstance(exc, exceptions.ValidationError):
        code, message = "validation_error", "Invalid input."
        details = response.data
        if isinstance(details, list):
            details = {"non_field_errors": details}
    else:
        detail = exc.detail
        code = getattr(detail, "code", None) or exc.default_code
        message = str(detail)
        if isinstance(exc, exceptions.Throttled) and exc.wait is not None:
            details = {"retry_after": int(exc.wait)}

    response.data = error_body(code, message, details)
    return response


@csrf_exempt
def api_not_found(request, exception=None):
    return JsonResponse(error_body("not_found", NOT_FOUND_MESSAGE), status=404)


def handler404(request, exception):
    if request.path.startswith("/api/"):
        return api_not_found(request)
    return defaults.page_not_found(request, exception)


def handler500(request):
    if request.path.startswith("/api/"):
        return JsonResponse(error_body("server_error", SERVER_ERROR_MESSAGE), status=500)
    return defaults.server_error(request)
