"""Settings shared by every environment. All values come from the process environment."""

from decimal import Decimal
from ipaddress import ip_network
from pathlib import Path

import environ
from celery.schedules import crontab
from kombu import Queue

BASE_DIR = Path(__file__).resolve().parents[2]
env = environ.Env()

# Public development values. prod.py refuses to start with either of them.
DEV_SECRET_KEY = "dev-only-insecure-secret-key-never-use-in-production"  # noqa: S105
DEV_FERNET_KEY = "bWF2aW8tZGV2LW9ubHktZmVybmV0LWtleS0zMmJ5dGU="

SECRET_KEY = env.str("SECRET_KEY", default=DEV_SECRET_KEY)
FERNET_KEYS = [
    key.strip() for key in env.list("FERNET_KEYS", default=[DEV_FERNET_KEY]) if key.strip()
]
DEBUG = False
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[])

INSTALLED_APPS = [
    "jazzmin",  # the look of the admin; has to come before it
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "drf_spectacular",
    "apps.core",
    "apps.accounts",
    "apps.workspaces",
    "apps.products",
    "apps.intelligence",
    "apps.reports",
    "apps.audit",
    "apps.notifications",
    "apps.ai",
    "apps.usage",
    "apps.agent",
    "apps.strategy",
    "apps.tasks",
    "apps.content",
    "apps.integrations",
    "apps.publishing",
    "apps.tracking",
    "apps.chat",
]

MIDDLEWARE = [
    "apps.core.middleware.RequestIDMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASES = {
    "default": env.db("DATABASE_URL", default="postgres://mavio:mavio@127.0.0.1:5433/mavio")
}
DATABASES["default"].setdefault("OPTIONS", {}).setdefault("connect_timeout", 5)
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REDIS_URL = env.str("REDIS_URL", default="redis://127.0.0.1:6380/0")
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
        "OPTIONS": {"socket_connect_timeout": 2, "socket_timeout": 2},
    }
}

JAZZMIN_SETTINGS = {
    "site_title": "Mavio",
    "site_header": "Mavio",
    "site_brand": "Mavio",
    "welcome_sign": "Mavio administration",
    "copyright": "Mavio",
    # Nothing is loaded from other sites, and nobody restyles the admin from a page.
    "use_google_fonts_cdn": False,
    "show_ui_builder": False,
    "order_with_respect_to": [
        "ai",
        "ai.providercredential",
        "ai.aimodel",
        "ai.modelroute",
        "usage",
        "usage.spendingreport",
        "usage.providerstatement",
        "core",
        "accounts",
    ],
    "icons": {
        "ai": "fas fa-robot",
        "ai.providercredential": "fas fa-key",
        "ai.aimodel": "fas fa-microchip",
        "ai.modelroute": "fas fa-route",
        "usage": "fas fa-coins",
        "usage.spendingreport": "fas fa-chart-bar",
        "usage.providerstatement": "fas fa-file-invoice-dollar",
        "core": "fas fa-server",
        "core.backupdelivery": "fas fa-cloud-upload-alt",
        "accounts": "fas fa-users",
        "accounts.user": "fas fa-user",
    },
}
JAZZMIN_UI_TWEAKS = {"default_theme_mode": "auto"}

AUTH_USER_MODEL = "accounts.User"
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
        "OPTIONS": {"user_attributes": ("email", "full_name")},
    },
]

SESSION_ENGINE = "django.contrib.sessions.backends.cached_db"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"

CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])
CORS_ALLOW_CREDENTIALS = True
CORS_URLS_REGEX = r"^/api/"
CORS_ALLOW_HEADERS = (
    "accept",
    "authorization",
    "content-type",
    "idempotency-key",
    "last-event-id",
    "x-csrftoken",
    "x-request-id",
)
CORS_EXPOSE_HEADERS = ["retry-after", "x-request-id"]
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=CORS_ALLOWED_ORIGINS)

TRUSTED_PROXIES = [
    ip_network(value.strip(), strict=False)
    for value in env.list("TRUSTED_PROXIES", default=[])
    if value.strip()
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

# The web app; links in emails point there.
FRONTEND_URL = env.str("FRONTEND_URL", default="http://localhost:3000")

# Only while no mail can be sent and before real customers: a new account counts as verified, so
# anyone can sign up with somebody else's address and see the invitations sent to it.
AUTO_VERIFY_EMAIL = env.bool("AUTO_VERIFY_EMAIL", default=False)

DEFAULT_FROM_EMAIL = env.str("DEFAULT_FROM_EMAIL", default="Mavio <no-reply@localhost>")
_email = env.email_url("EMAIL_URL", default="consolemail://")
_SMTP_OPTIONS = {
    "host": "EMAIL_HOST",
    "port": "EMAIL_PORT",
    "username": "EMAIL_HOST_USER",
    "password": "EMAIL_HOST_PASSWORD",
    "use_tls": "EMAIL_USE_TLS",
    "use_ssl": "EMAIL_USE_SSL",
}
MAILERS = {"default": {"BACKEND": _email["EMAIL_BACKEND"]}}
if _email["EMAIL_BACKEND"].endswith("smtp.EmailBackend"):
    MAILERS["default"]["OPTIONS"] = {"timeout": 10} | {
        option: _email[name] for option, name in _SMTP_OPTIONS.items() if _email.get(name)
    }

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Uploaded documents and icons. Never served by URL: only authorised views read them. Web and
# worker processes must see the same files: in production, one volume on one server.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    "private": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {
            "location": env.str("PRIVATE_FILES_ROOT", default=str(BASE_DIR / "var" / "private")),
            "file_permissions_mode": 0o640,
        },
    },
}

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["apps.accounts.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
        "apps.accounts.permissions.IsEmailVerified",
    ],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_PAGINATION_CLASS": "apps.core.pagination.CursorPagination",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "apps.core.errors.exception_handler",
    # Throttling must not believe X-Forwarded-For, which any client can set.
    "NUM_PROXIES": 0,
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Mavio API",
    "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SCHEMA_PATH_PREFIX": r"/api/v1",
    "COMPONENT_SPLIT_REQUEST": True,
    "ENUM_NAME_OVERRIDES": {
        "LanguageEnum": "apps.core.choices.Language",
        "RoleEnum": "apps.workspaces.models.Role",
        "AssignableRoleEnum": "apps.workspaces.models.ASSIGNABLE_ROLES",
        "StatusEnum": "apps.workspaces.models.InvitationStatus",
        "SourceStatusEnum": "apps.intelligence.models.SourceStatus",
        "ReviewStatusEnum": "apps.intelligence.models.ReviewStatus",
        "SourceTypeEnum": "apps.intelligence.models.SourceType",
        "FactKeyEnum": "apps.intelligence.models.FactKey",
        "AudienceKindEnum": "apps.intelligence.models.AudienceKind",
        "ModelAliasEnum": "apps.ai.models.Alias",
        "OperationEnum": "apps.usage.models.Operation",
        "SourceEnum": "apps.content.models.VersionSource",
        "ImageSourceEnum": "apps.content.models.IMAGE_SOURCES",
        "ImageProposalStatusEnum": "apps.content.models.ProposalStatus",
        "UsageRecordStatusEnum": "apps.usage.models.UsageStatus",
        "RunStatusEnum": "apps.agent.models.RunStatus",
        "StageStatusEnum": "apps.agent.models.StageStatus",
        "ContentStatusEnum": "apps.content.selectors.STATUSES",
        "TelegramStatusEnum": "apps.integrations.serializers.STATUSES",
        "PublicationStatusEnum": "apps.publishing.models.PublicationStatus",
        "AgentStatusEnum": "apps.agent.models.AgentStatus",
        "WeekdayEnum": "apps.agent.models.Weekday",
        "MetricStatusEnum": "apps.core.metrics.STATUSES",
        "TrackingStatusEnum": "apps.tracking.serializers.STATUSES",
        "ProductStatusEnum": "apps.products.models.ProductStatus",
        "StrategyStatusEnum": "apps.strategy.models.VersionStatus",
        "StrategyAuthorEnum": "apps.strategy.models.Author",
        "SuggestionStatusEnum": "apps.strategy.models.SuggestionStatus",
        "PlanStatusEnum": "apps.strategy.models.PlanStatus",
        "TaskStatusEnum": "apps.tasks.models.TaskStatus",
        "ReferenceTypeEnum": "apps.chat.reading.REFERENCES",
        "MessageStatusEnum": "apps.chat.models.MessageStatus",
        "MessageRoleEnum": "apps.chat.models.Role",
        "TaskTypeEnum": "apps.tasks.models.TaskType",
        "PriorityEnum": "apps.tasks.models.Priority",
        "AssigneeTypeEnum": "apps.tasks.models.AssigneeType",
        "TaskChannelEnum": "apps.tasks.models.Channel",
        "CancelScopeEnum": "apps.tasks.serializers.CANCEL_SCOPES",
        "PlanStateEnum": "apps.strategy.serializers.PLAN_STATES",
    },
}

# The monthly AI budget of a workspace that has not set its own.
AI_DEFAULT_MONTHLY_BUDGET_USD = Decimal(env.str("AI_DEFAULT_MONTHLY_BUDGET_USD", default="50.00"))
# Output limit of a call that does not set one; it is reserved in full before the call.
AI_DEFAULT_MAX_OUTPUT_TOKENS = 16_000
# A reservation this old belongs to a dead process. Longer than any call can take.
AI_RESERVATION_SECONDS = 2 * 60 * 60
# Exact base URLs of local model servers (Ollama, vLLM); every other one must be public https.
AI_ALLOWED_LOCAL_BASE_URLS = [
    url.strip().rstrip("/")
    for url in env.list("AI_ALLOWED_LOCAL_BASE_URLS", default=[])
    if url.strip()
]

# A run whose worker has not been heard of for this long is taken as lost.
AGENT_LEASE_SECONDS = 60
# Live run events (server-sent events): how often the database is read, the longest silence, the
# longest connection (the browser then reconnects) and the open streams one user may have.
AGENT_STREAM_POLL_SECONDS = 1.0
AGENT_STREAM_HEARTBEAT_SECONDS = 15.0
AGENT_STREAM_SECONDS = 300.0
AGENT_STREAMS_PER_USER = 6

CELERY_BROKER_URL = env.str("CELERY_BROKER_URL", default=REDIS_URL)
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
# A redirect queues its click: an unreachable broker must not hold a reader. Without these a
# publish gives up after about 6 seconds; with them, after 1 to 2.
CELERY_BROKER_TRANSPORT_OPTIONS = {
    "socket_connect_timeout": 1,
    "max_retries": 1,
    "interval_start": 0,
    "interval_step": 0,
    "interval_max": 0,
}
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TIMEZONE = "UTC"
CELERY_ENABLE_UTC = True
CELERY_TASK_QUEUES = [Queue("ai"), Queue("publish"), Queue("default")]
CELERY_TASK_DEFAULT_QUEUE = "default"
CELERY_TASK_ROUTES = {
    "apps.publishing.tasks.*": {"queue": "publish"},
    "apps.ai.tasks.*": {"queue": "ai"},
    "apps.agent.tasks.execute_run": {"queue": "ai"},
    "apps.content.tasks.check_facts": {"queue": "ai"},
}
CELERY_RESULT_BACKEND = None
CELERY_TASK_IGNORE_RESULT = True
CELERY_BEAT_SCHEDULE = {
    "cleanup": {"task": "apps.core.tasks.cleanup", "schedule": crontab(hour=3, minute=15)},
    "fail-stale-syncs": {
        "task": "apps.intelligence.tasks.fail_stale_syncs",
        "schedule": crontab(minute="*/5"),
    },
    "settle-expired-ai-reservations": {
        "task": "apps.usage.tasks.settle_expired_reservations",
        "schedule": crontab(minute="*/10"),
    },
    "recover-agent-runs": {"task": "apps.agent.tasks.recover_runs", "schedule": 30.0},
    "publish-due-posts": {"task": "apps.publishing.tasks.tick", "schedule": 15.0},
    "check-telegram": {"task": "apps.integrations.tasks.check_connections", "schedule": 60.0},
    "weekly-reports": {"task": "apps.reports.tasks.weekly_reports", "schedule": 600.0},
    "agent-automation": {"task": "apps.agent.tasks.automate", "schedule": 300.0},
    # One per queue, so that each worker shows that it is alive (`manage.py monitor`).
    **{
        f"heartbeat-{queue}": {
            "task": "apps.core.tasks.heartbeat",
            "args": (queue,),
            "schedule": 60.0,
            "options": {"queue": queue, "expires": 600},
        }
        for queue in ("ai", "publish", "default")
    },
}

# Telegram. The address is not read from the environment: the bot token goes with it.
TELEGRAM_API_URL = "https://api.telegram.org"
# Off: nothing can be sent to the real Telegram. Connecting and checking still work.
TELEGRAM_SENDING = env.bool("TELEGRAM_SENDING", default=False)

# Where short tracked links begin, e.g. https://go.example.com. Empty until a domain is decided:
# posts then carry the address itself with UTM parameters.
TRACKING_BASE_URL = env.str("TRACKING_BASE_URL", default="")

LOG_LEVEL = env.str("LOG_LEVEL", default="INFO")
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "request_id": {"()": "apps.core.logs.RequestIDFilter"},
        "redact": {"()": "apps.core.logs.RedactingFilter"},
    },
    "formatters": {"json": {"()": "apps.core.logs.JsonFormatter"}},
    "handlers": {
        "stdout": {
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stdout",
            "filters": ["request_id", "redact"],
            "formatter": "json",
        },
        "null": {"class": "logging.NullHandler"},
    },
    "root": {"handlers": ["stdout"], "level": LOG_LEVEL},
    "loggers": {
        # These come with their own handlers, which would bypass redaction.
        **{
            name: {"handlers": [], "propagate": True}
            for name in ("django", "django.server", "uvicorn", "uvicorn.access", "uvicorn.error")
        },
        # AI SDKs and their HTTP client can log prompts, answers and headers, also when an
        # environment variable switches their debug logging on. None of it may reach ours.
        **{
            name: {"handlers": ["null"], "propagate": False}
            for name in (
                "anthropic",
                "openai",
                "google_genai",
                "google.genai",
                "google_auth",
                "httpx",
                "httpx2",
                "httpcore",
                "httpcore2",
            )
        },
    },
}

# Where the backups lie, as this process sees it; `manage.py monitor` looks there.
BACKUP_DIR = env.str("BACKUP_DIR", default="")
# Optional: errors are also posted here (apps.core.errorhook). Empty: nothing leaves.
ERROR_WEBHOOK_URL = env.str("ERROR_WEBHOOK_URL", default="")
if ERROR_WEBHOOK_URL.startswith("https://"):
    LOGGING["handlers"]["webhook"] = {
        "()": "apps.core.errorhook.WebhookHandler",
        "url": ERROR_WEBHOOK_URL,
        "filters": ["redact"],
    }
    LOGGING["root"]["handlers"].append("webhook")
