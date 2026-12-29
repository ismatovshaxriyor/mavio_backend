"""What tells that the running system needs a person. Read only, but for the heartbeats.

Beat sends a heartbeat to every queue each minute. A worker writes down when it ran it, so an
old one means that beat or that queue's worker stopped, or that the queue is backed up.
"""

import time
from datetime import timedelta
from pathlib import Path

import redis
from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.utils import timezone

from apps.agent.models import AgentRun, RunStatus
from apps.core.backup_delivery import active
from apps.publishing.dispatch import ATTEMPT_EXPIRES
from apps.publishing.models import Publication, PublicationStatus

QUEUES = ("ai", "publish", "default")
# Seconds without a heartbeat. A run may hold an AI worker for a quarter of an hour.
SILENT_AFTER = {"ai": 20 * 60, "publish": 5 * 60, "default": 5 * 60}
QUEUE_LENGTH = 100
BACKUP_AGE = 26 * 60 * 60


def beat(queue: str) -> None:
    cache.set(f"heartbeat:{queue}", time.time(), None)


def _result(check, ok, value=None, detail="") -> dict:
    return {"check": check, "ok": ok, "value": value, "detail": detail}


def heartbeat(queue: str) -> dict:
    seen = cache.get(f"heartbeat:{queue}")
    if seen is None:
        return _result(f"heartbeat_{queue}", False, None, "never seen")
    age = int(time.time() - seen)
    return _result(f"heartbeat_{queue}", age <= SILENT_AFTER[queue], age, "seconds ago")


def _database() -> dict:
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return _result("database", True)


def _queues() -> list[dict]:
    broker = redis.Redis.from_url(settings.CELERY_BROKER_URL, socket_timeout=3)
    with broker:
        lengths = {queue: broker.llen(queue) for queue in QUEUES}
    return [_result(f"queue_{q}", n <= QUEUE_LENGTH, n, "waiting") for q, n in lengths.items()]


def _runs() -> dict:
    now = timezone.now()
    lost = AgentRun.objects.filter(
        status=RunStatus.RUNNING, lease_expires_at__lt=now - timedelta(minutes=5)
    ).count()
    waiting = AgentRun.objects.filter(
        status=RunStatus.QUEUED, queued_at__lt=now - timedelta(minutes=20)
    ).count()
    return _result("stuck_runs", not lost + waiting, lost + waiting, "runs")


def _publications() -> list[dict]:
    now = timezone.now()
    uncertain = Publication.objects.filter(status=PublicationStatus.UNCERTAIN).count()
    hanging = Publication.objects.filter(
        status=PublicationStatus.DISPATCHING, updated_at__lt=now - 2 * ATTEMPT_EXPIRES
    ).count()
    late = Publication.objects.filter(
        status=PublicationStatus.SCHEDULED, scheduled_at__lt=now - timedelta(minutes=10)
    ).count()
    return [
        _result("uncertain_publications", not uncertain, uncertain, "a person has to say"),
        _result("stuck_publications", not hanging + late, hanging + late, "not moving"),
    ]


def backups(directory: str) -> dict:
    """From the files that the backup job leaves beside the backups (docs/RUNBOOK.md)."""
    if not directory:
        return _result("backup", True, None, "not watched: BACKUP_DIR is not set")
    folder = Path(directory)
    if (folder / "last-failure").exists():
        return _result("backup", False, None, "the last backup failed")
    try:
        age = int(time.time() - (folder / "last-success").stat().st_mtime)
    except OSError:
        return _result("backup", False, None, "no backup has succeeded")
    return _result("backup", age <= BACKUP_AGE, age, "seconds since the last one")


def backup_copy() -> dict:
    """The copy off the server, if one is set up in the admin."""
    delivery = active()
    if delivery is None:
        return _result("backup_copy", True, None, "not set up")
    if delivery.last_error:
        return _result("backup_copy", False, None, delivery.last_error)
    since = max(filter(None, (delivery.last_sent_at, delivery.watched_from)), default=None)
    age = int((timezone.now() - (since or delivery.created_at)).total_seconds())
    return _result("backup_copy", age <= BACKUP_AGE, age, "seconds since the last copy")


def email_verification() -> dict:
    """A reminder, not a fault: it is somebody's decision, but it has to end before launch."""
    off = settings.AUTO_VERIFY_EMAIL
    detail = "OFF: AUTO_VERIFY_EMAIL is set, not for real customers" if off else "on"
    return _result("email_verification", True, None, detail)


def run(only: str = "") -> list[dict]:
    """A check that cannot run is a failed one: the reason is in the log, not the output."""
    groups = {
        "database": lambda: [_database()],
        "heartbeat": lambda: [heartbeat(queue) for queue in QUEUES],
        "queues": _queues,
        "runs": lambda: [_runs()],
        "publications": _publications,
        "backup": lambda: [backups(settings.BACKUP_DIR), backup_copy()],
        "email_verification": lambda: [email_verification()],
    }
    found = []
    for name, check in groups.items():
        if only and name != only:
            continue
        try:
            found += check()
        except Exception as error:
            found.append(_result(name, False, None, f"cannot check: {type(error).__name__}"))
    return found
