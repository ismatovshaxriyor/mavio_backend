"""Housekeeping."""

from datetime import timedelta
from importlib import import_module

from celery import shared_task
from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import AccountToken
from apps.content import proposals
from apps.core import monitor
from apps.core.idempotency import LIFETIME
from apps.core.models import IdempotencyRecord
from apps.tracking import clicks

DEAD_TOKEN_RETENTION = timedelta(days=30)


@shared_task
def heartbeat(queue: str):
    monitor.beat(queue)


@shared_task
def cleanup():
    """Delete rows that can no longer be used. Safe to run any number of times."""
    now = timezone.now()
    IdempotencyRecord.objects.filter(created_at__lt=now - LIFETIME).delete()
    cutoff = now - DEAD_TOKEN_RETENTION
    clicks.forget_old()
    proposals.expire(now)
    AccountToken.objects.filter(Q(expires_at__lt=cutoff) | Q(used_at__lt=cutoff)).delete()
    # The queryset delete cascades to the matching UserSession rows.
    import_module(settings.SESSION_ENGINE).SessionStore.clear_expired()
