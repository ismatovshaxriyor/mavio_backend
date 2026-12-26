"""Probes for the orchestrator. Unauthenticated, outside the versioned API."""

import logging

import redis
from django.conf import settings
from django.db import connection
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from apps.core.errors import error_body

logger = logging.getLogger(__name__)


def _check_database():
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")


def _check_redis():
    with redis.Redis.from_url(
        settings.REDIS_URL, socket_connect_timeout=2, socket_timeout=2
    ) as client:
        client.ping()


@never_cache
@require_safe
def healthz(request):
    return JsonResponse({"status": "ok"})


@never_cache
@require_safe
def readyz(request):
    checks = {}
    for name, check in (("database", _check_database), ("redis", _check_redis)):
        try:
            check()
            checks[name] = "ok"
        except Exception:
            # The reason goes to the log only: it can name hosts and ports.
            logger.exception("Readiness check failed: %s", name)
            checks[name] = "failed"
    if "failed" in checks.values():
        return JsonResponse(
            error_body("not_ready", "A dependency is unavailable.", checks), status=503
        )
    return JsonResponse({"status": "ok", "checks": checks})
