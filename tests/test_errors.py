import pytest
from django.test import RequestFactory
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.core.errors import handler404, handler500
from tests.urls import SECRET

pytestmark = pytest.mark.urls("tests.urls")


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def user(db):
    return User.objects.create_user(
        "owner@example.com",
        "a-long-password-1",
        full_name="Owner",
        email_verified_at=timezone.now(),
    )


def assert_error(response, status, code):
    assert response.status_code == status
    assert response["Content-Type"] == "application/json"
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "details"}
    assert body["error"]["code"] == code
    return body["error"]


def test_validation_error_has_field_details(api):
    error = assert_error(api.post("/api/v1/test/validate", {"count": "x"}), 400, "validation_error")
    assert error["message"] == "Invalid input."
    assert set(error["details"]) == {"name", "count"}


def test_validation_error_for_a_non_object_body(api):
    error = assert_error(api.post("/api/v1/test/validate", [1]), 400, "validation_error")
    assert "non_field_errors" in error["details"]


def test_malformed_json(api):
    response = api.post("/api/v1/test/validate", "{", content_type="application/json")
    assert_error(response, 400, "parse_error")


def test_form_bodies_are_not_accepted(api):
    response = api.post("/api/v1/test/validate", {"name": "a"}, format="multipart")
    assert_error(response, 415, "unsupported_media_type")


def test_anonymous_gets_401(api):
    response = api.get("/api/v1/test/private")
    assert_error(response, 401, "not_authenticated")
    assert response["WWW-Authenticate"] == "Session"


def test_signed_in_user_is_allowed(api, user):
    api.force_login(user)
    assert api.get("/api/v1/test/private").status_code == 200


def test_unverified_user_is_refused_by_default(api, user):
    user.email_verified_at = None
    user.save()
    api.force_login(user)
    assert_error(api.get("/api/v1/test/private"), 403, "email_not_verified")


def test_permission_denied_hides_the_reason(api):
    error = assert_error(api.get("/api/v1/test/forbidden"), 403, "permission_denied")
    assert "internal" not in error["message"]


def test_csrf_is_enforced_for_sessions(user):
    client = APIClient(enforce_csrf_checks=True)
    client.force_login(user)
    assert_error(client.post("/api/v1/test/private"), 403, "csrf_failed")


def test_not_found_from_a_view_hides_the_reason(api):
    error = assert_error(api.get("/api/v1/test/missing"), 404, "not_found")
    assert error["message"] == "Not found."


@pytest.mark.parametrize("method", ["get", "post", "delete"])
def test_unknown_api_path(method):
    client = APIClient(enforce_csrf_checks=True)
    assert_error(getattr(client, method)("/api/v1/nope"), 404, "not_found")


def test_method_not_allowed(api):
    assert_error(api.delete("/api/v1/test/domain"), 405, "method_not_allowed")


def test_domain_error_keeps_code_and_details(api):
    error = assert_error(api.get("/api/v1/test/domain"), 409, "version_conflict")
    assert error["details"] == {"version": 3}


def test_throttled_says_when_to_retry(api):
    assert api.get("/api/v1/test/throttled").status_code == 200
    # A forged header must not give a new bucket.
    response = api.get("/api/v1/test/throttled", HTTP_X_FORWARDED_FOR="203.0.113.9")
    error = assert_error(response, 429, "throttled")
    assert 0 < error["details"]["retry_after"] <= 60
    assert response["Retry-After"]


def test_unhandled_exception_leaks_nothing_and_is_logged(api, log_output):
    response = api.get("/api/v1/test/boom")
    assert_error(response, 500, "server_error")
    for leaked in (b"hunter2", b"RuntimeError", b"Traceback", SECRET.encode()):
        assert leaked not in response.content
    entry = next(e for e in log_output() if e["message"] == "Unhandled exception")
    assert "RuntimeError" in entry["exception"]
    assert "Traceback" in entry["exception"]
    assert SECRET not in log_output.raw()
    assert entry["request_id"] == response["X-Request-ID"]


@pytest.mark.parametrize(
    ("handler", "args", "status", "code"),
    [(handler404, (None,), 404, "not_found"), (handler500, (), 500, "server_error")],
)
def test_django_level_handlers(handler, args, status, code):
    response = handler(RequestFactory().get("/api/v1/x"), *args)
    assert_error_response = response.content.decode()
    assert response.status_code == status
    assert f'"code": "{code}"' in assert_error_response


def test_handlers_leave_other_paths_as_html():
    request = RequestFactory().get("/somewhere")
    assert handler404(request, Exception())["Content-Type"].startswith("text/html")
    assert handler500(request)["Content-Type"].startswith("text/html")
