from .base import *  # noqa: F403

ALLOWED_HOSTS = ["testserver", "localhost"]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
# In-process cache: tests may clear it without touching a shared Redis.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
# Nothing listens there: a test that loses its fake Telegram must not reach the real one.
TELEGRAM_API_URL = "http://127.0.0.1:9"
TELEGRAM_SENDING = False
TRACKING_BASE_URL = ""
