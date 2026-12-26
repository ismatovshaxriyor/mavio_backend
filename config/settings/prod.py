"""Production settings. Fails closed: an unsafe or missing value stops the process."""

from cryptography.fernet import Fernet
from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F403
from .base import (
    ALLOWED_HOSTS,
    CORS_ALLOWED_ORIGINS,
    CSRF_TRUSTED_ORIGINS,
    DATABASES,
    DEV_FERNET_KEY,
    DEV_SECRET_KEY,
    ERROR_WEBHOOK_URL,
    FERNET_KEYS,
    FRONTEND_URL,
    MAILERS,
    TRACKING_BASE_URL,
    env,
)

DEBUG = False

if env.str("SECRET_KEY", default="") in ("", DEV_SECRET_KEY):
    raise ImproperlyConfigured("SECRET_KEY must be set to a non-development value.")

if not env.str("FERNET_KEYS", default="") or not FERNET_KEYS or DEV_FERNET_KEY in FERNET_KEYS:
    raise ImproperlyConfigured("FERNET_KEYS must be set to non-development keys.")
for _key in FERNET_KEYS:
    try:
        Fernet(_key)
    except ValueError:
        raise ImproperlyConfigured("FERNET_KEYS contains an invalid Fernet key.") from None

if not ALLOWED_HOSTS:
    raise ImproperlyConfigured("ALLOWED_HOSTS must not be empty.")

if (
    not env.str("DATABASE_URL", default="")
    or DATABASES["default"]["ENGINE"] != "django.db.backends.postgresql"
):
    raise ImproperlyConfigured("DATABASE_URL must point to a PostgreSQL database.")

# Opening a connection costs more than most queries. For the web process only: every process has
# a pool of its own, and PostgreSQL allows 100 connections in all.
DB_POOL_MAX = env.int("DB_POOL_MAX", default=0)
if DB_POOL_MAX:
    DATABASES["default"]["CONN_HEALTH_CHECKS"] = True
    DATABASES["default"]["OPTIONS"]["pool"] = {
        "min_size": 1,
        "max_size": DB_POOL_MAX,
        "timeout": 10,
    }

# These origins act with a signed-in person's cookies.
if any(
    not origin.startswith("https://") for origin in (*CORS_ALLOWED_ORIGINS, *CSRF_TRUSTED_ORIGINS)
):
    raise ImproperlyConfigured("CORS_ALLOWED_ORIGINS and CSRF_TRUSTED_ORIGINS must be https.")

if ERROR_WEBHOOK_URL and not ERROR_WEBHOOK_URL.startswith("https://"):
    raise ImproperlyConfigured("ERROR_WEBHOOK_URL must be an https address.")

if TRACKING_BASE_URL and not TRACKING_BASE_URL.startswith("https://"):
    raise ImproperlyConfigured("TRACKING_BASE_URL must be an https address.")
if not env.str("FRONTEND_URL", default="") or not FRONTEND_URL.startswith("https://"):
    raise ImproperlyConfigured("FRONTEND_URL must be the https address of the web app.")

# The console backend would print reset and invitation links into the logs.
if not MAILERS["default"]["BACKEND"].endswith("smtp.EmailBackend") or not env.str(
    "EMAIL_URL", default=""
):
    raise ImproperlyConfigured("EMAIL_URL must point to an SMTP server.")

if not env.str("DEFAULT_FROM_EMAIL", default=""):
    raise ImproperlyConfigured("DEFAULT_FROM_EMAIL must be set.")

SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=True)
# Health probes talk plain HTTP to the process itself.
SECURE_REDIRECT_EXEMPT = [r"^healthz$", r"^readyz$"]
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=31536000)
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
# Leaving the browsers' preload list takes months, so joining it must be a deliberate choice.
SECURE_HSTS_PRELOAD = env.bool("SECURE_HSTS_PRELOAD", default=False)
SILENCED_SYSTEM_CHECKS = ["security.W021"]
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
