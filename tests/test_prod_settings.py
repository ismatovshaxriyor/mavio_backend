"""Production settings are imported in a child process with a controlled environment."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from config.settings.base import DEV_FERNET_KEY, DEV_SECRET_KEY

ROOT = Path(__file__).resolve().parents[1]
KEY = Fernet.generate_key().decode()
SAFE = {
    "SECRET_KEY": "x9!Kq2-not-the-dev-value-" * 3,
    "FERNET_KEYS": KEY,
    "ALLOWED_HOSTS": "api.example.com",
    "DATABASE_URL": "postgres://u:p@db.example.com:5432/mavio",
    "FRONTEND_URL": "https://app.example.com",
    "EMAIL_URL": "smtp+tls://u:p@smtp.example.com:587",
    "DEFAULT_FROM_EMAIL": "no-reply@example.com",
}
PROBE = """
import json, django
django.setup()
from django.conf import settings as s
names = ["DEBUG", "SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE", "SESSION_COOKIE_HTTPONLY",
         "SESSION_COOKIE_SAMESITE", "SECURE_SSL_REDIRECT", "SECURE_HSTS_SECONDS",
         "SECURE_PROXY_SSL_HEADER", "SESSION_ENGINE", "PASSWORD_HASHERS", "CACHES",
         "DATABASES"]
print(json.dumps({n: getattr(s, n) for n in names}))
"""


def load(**changes):
    env = {"PATH": os.environ["PATH"], "DJANGO_SETTINGS_MODULE": "config.settings.prod"}
    env |= {k: v for k, v in (SAFE | changes).items() if v is not None}
    return subprocess.run(
        [sys.executable, "-c", PROBE], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60
    )


def test_safe_values_start_hardened():
    result = load()
    assert result.returncode == 0, result.stderr
    values = json.loads(result.stdout)
    assert values["DEBUG"] is False
    assert values["SESSION_COOKIE_SECURE"] and values["CSRF_COOKIE_SECURE"]
    assert values["SESSION_COOKIE_HTTPONLY"] and values["SESSION_COOKIE_SAMESITE"] == "Lax"
    assert values["SECURE_SSL_REDIRECT"] and values["SECURE_HSTS_SECONDS"] >= 31536000
    assert values["SECURE_PROXY_SSL_HEADER"] == ["HTTP_X_FORWARDED_PROTO", "https"]
    assert values["SESSION_ENGINE"] == "django.contrib.sessions.backends.cached_db"
    assert values["CACHES"]["default"]["BACKEND"].endswith("RedisCache")
    assert values["PASSWORD_HASHERS"][0].endswith("Argon2PasswordHasher")


def test_a_connection_pool_only_where_it_is_asked_for():
    def options(**changes):
        return json.loads(load(**changes).stdout)["DATABASES"]["default"]["OPTIONS"]

    assert "pool" not in options()
    assert options(DB_POOL_MAX="10")["pool"]["max_size"] == 10


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SECRET_KEY", None),
        ("SECRET_KEY", ""),
        ("SECRET_KEY", DEV_SECRET_KEY),
        ("FERNET_KEYS", None),
        ("FERNET_KEYS", ""),
        ("FERNET_KEYS", " , "),
        ("FERNET_KEYS", DEV_FERNET_KEY),
        ("FERNET_KEYS", f"{KEY},{DEV_FERNET_KEY}"),
        ("FERNET_KEYS", "not-a-fernet-key"),
        ("ALLOWED_HOSTS", None),
        ("ALLOWED_HOSTS", ""),
        ("DATABASE_URL", None),
        ("DATABASE_URL", "sqlite:////tmp/db.sqlite3"),
        ("DATABASE_URL", "mysql://u:p@h/db"),
        ("FRONTEND_URL", None),
        ("FRONTEND_URL", "http://app.example.com"),
        ("EMAIL_URL", None),
        ("EMAIL_URL", "consolemail://"),
        ("EMAIL_URL", "locmemmail://"),
        ("DEFAULT_FROM_EMAIL", None),
        ("CORS_ALLOWED_ORIGINS", "http://app.example.com"),
        ("CSRF_TRUSTED_ORIGINS", "http://app.example.com"),
        ("ERROR_WEBHOOK_URL", "http://errors.example.com"),
    ],
)
def test_unsafe_values_are_refused(name, value):
    result = load(**{name: value})
    assert result.returncode != 0
    assert "ImproperlyConfigured" in result.stderr
    assert name in result.stderr
