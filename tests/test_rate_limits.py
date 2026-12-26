import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
import time_machine
from django.conf import settings as django_settings
from django.urls import reverse
from rest_framework.exceptions import Throttled

from apps.core import ratelimit
from tests.helpers import NEW_PASSWORD, PASSWORD, assert_error, client_for, make_user

pytestmark = pytest.mark.django_db

START = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def frozen():
    """Inside one window, whenever the suite runs."""
    with time_machine.travel(START, tick=False) as traveller:
        yield traveller


def post(path, body, address="198.51.100.7"):
    return client_for(REMOTE_ADDR=address).post(f"/api/v1/auth/{path}", body)


def login(email, address="198.51.100.7"):
    return post("login", {"email": email, "password": "wrong-password-1"}, address)


def assert_throttled(response):
    error = assert_error(response, 429, "throttled")
    assert error["details"]["retry_after"] > 0 and response["Retry-After"]


def test_login_limit_per_email_and_address(frozen):
    make_user("a@example.com")
    for _ in range(10):
        assert login("a@example.com").status_code == 400
    right = {"email": "A@Example.com", "password": PASSWORD}
    assert_throttled(post("login", right))
    # The stranger who used up their attempts has not locked the owner out.
    assert post("login", right, "203.0.113.1").status_code == 200
    assert login("b@example.com").status_code == 400
    frozen.shift(15 * 60)
    assert login("a@example.com").status_code == 400


def test_login_limit_per_email_across_addresses(frozen):
    for n in range(100):
        assert login("a@example.com", f"203.0.113.{n}").status_code == 400
    frozen.shift(15 * 60)
    assert_throttled(login("a@example.com", "198.51.100.1"))
    assert login("b@example.com").status_code == 400
    frozen.shift(45 * 60)
    assert login("a@example.com").status_code == 400


def test_blocked_attempts_do_not_count_against_the_email():
    for _ in range(200):
        login("a@example.com")
    assert login("a@example.com", "203.0.113.1").status_code == 400


def test_login_limit_per_address_spares_other_addresses():
    for n in range(50):
        assert login(f"user{n}@example.com").status_code == 400
    assert_throttled(login("victim@example.com"))
    assert login("victim@example.com", "203.0.113.1").status_code == 400


@pytest.mark.parametrize("path", ["forgot-password", "resend-verification"])
def test_mail_limits(path):
    for _ in range(3):
        assert post(path, {"email": "a@example.com"}).status_code == 202
    assert_throttled(post(path, {"email": "a@example.com"}, "203.0.113.1"))
    for n in range(17):
        assert post(path, {"email": f"u{n}@example.com"}).status_code == 202
    assert_throttled(post(path, {"email": "last@example.com"}))


def test_register_limit():
    body = {"full_name": "A", "password": PASSWORD}
    for n in range(10):
        assert post("register", {**body, "email": f"u{n}@example.com"}).status_code == 202
    assert_throttled(post("register", {**body, "email": "x@example.com"}))


def test_token_limit_is_shared_by_verify_and_reset():
    for n in range(30):
        path = "verify-email" if n % 2 else "reset-password"
        assert post(path, {"token": "x", "password": NEW_PASSWORD}).status_code == 400
    assert_throttled(post("verify-email", {"token": "x"}))


def test_password_checks_are_limited():
    client = client_for(make_user())
    body = {"current_password": "wrong-password-1", "new_password": NEW_PASSWORD}
    for _ in range(10):
        assert client.post("/api/v1/me/password", body).status_code == 400
    assert_throttled(client.post("/api/v1/me/password", body))


@pytest.fixture
def redis_down(settings):
    settings.CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": "redis://127.0.0.1:1/0",
        }
    }


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("register", {"full_name": "A", "email": "a@example.com", "password": PASSWORD}),
        ("login", {"email": "a@example.com", "password": PASSWORD}),
        ("forgot-password", {"email": "a@example.com"}),
        ("resend-verification", {"email": "a@example.com"}),
        ("verify-email", {"token": "x"}),
        ("reset-password", {"token": "x", "password": NEW_PASSWORD}),
        ("confirm-email-change", {"token": "x"}),
    ],
)
def test_without_redis_the_endpoints_refuse(redis_down, path, body):
    make_user("a@example.com")
    response = post(path, body)
    assert_error(response, 503, "service_unavailable")
    assert b"127.0.0.1" not in response.content


def test_counting_is_atomic_in_redis(settings):
    settings.CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": django_settings.REDIS_URL,
        }
    }
    identity = uuid.uuid4().hex

    def attempt(_):
        try:
            ratelimit.hit("test", identity, 10, 60)
        except Throttled:
            return False
        return True

    with ThreadPoolExecutor(max_workers=10) as pool:
        assert sum(pool.map(attempt, range(40))) == 10


def test_admin_login_is_limited(client):
    make_user("root@example.com")
    url = reverse("admin:login")
    body = {"username": "Root@example.com", "password": "wrong-password-1"}
    for _ in range(10):
        assert client.post(url, body).status_code == 200
    response = client.post(url, body)
    assert response.status_code == 429 and response["Retry-After"]
    assert client.get(url).status_code == 200


def test_admin_login_without_redis(client, redis_down):
    body = {"username": "root@example.com", "password": PASSWORD}
    assert client.post(reverse("admin:login"), body).status_code == 503
