"""Server-sent events of one run.

The response is an asynchronous iterator, so under ASGI a viewer who is only waiting holds no
thread busy and no database connection: each read borrows a thread of the shared pool and closes
its connection. Before every read the session and the access to the product are checked again.
"""

import asyncio
import json

from asgiref.sync import sync_to_async
from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.http import Http404
from redis.exceptions import RedisError
from rest_framework import status

from apps.accounts.sessions import active_sessions
from apps.agent.models import ACTIVE_STATUSES, AgentRun, RunEvent
from apps.core.errors import APIError
from apps.workspaces.access import get_product_or_404

BATCH = 100
RETRY_MS = 3000


def acquire(user_id) -> str:
    """A slot among the streams one user may have open; `release` frees it."""
    # A slot whose process died frees itself.
    lifetime = int(settings.AGENT_STREAM_SECONDS) + 30
    try:
        for number in range(settings.AGENT_STREAMS_PER_USER):
            key = f"agent-stream:{user_id}:{number}"
            if cache.add(key, 1, lifetime):
                return key
    except RedisError:
        raise APIError(
            "service_unavailable",
            "Please try again in a moment.",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        ) from None
    raise APIError(
        "throttled",
        "Too many live connections are open.",
        status.HTTP_429_TOO_MANY_REQUESTS,
        {"retry_after": 30},
    )


def release(slot: str) -> None:
    try:
        cache.delete(slot)
    except RedisError:
        pass


def close_connection() -> None:
    """A transaction (only in tests) still needs its connection."""
    if not connection.in_atomic_block:
        connection.close()


def _read(run_id, user, session_key, after):
    """(events after `after`, whether nothing more will come); None when the viewer lost access."""
    try:
        if not user.__class__.objects.filter(pk=user.pk, is_active=True).exists():
            return None
        if not active_sessions(user).filter(session_id=session_key).exists():
            return None
        # The status before the events: a run that ends in between is read once more.
        run = AgentRun.objects.filter(pk=run_id).values("product_id", "status").first()
        if run is None:
            return None
        try:
            get_product_or_404(user, run["product_id"])
        except Http404:
            return None
        rows = list(
            RunEvent.objects.filter(run_id=run_id, sequence__gt=after)
            .order_by("sequence")
            .values_list("sequence", "type", "data")[:BATCH]
        )
        return rows, run["status"] not in ACTIVE_STATUSES and len(rows) < BATCH
    finally:
        close_connection()


async def events(run_id, user, session_key, after, slot):
    read = sync_to_async(_read, thread_sensitive=False)
    clock = asyncio.get_running_loop().time
    started = written = clock()
    try:
        yield f"retry: {RETRY_MS}\n\n"
        while clock() - started < settings.AGENT_STREAM_SECONDS:
            batch = await read(run_id, user, session_key, after)
            if batch is None:
                return
            rows, over = batch
            for sequence, type, data in rows:
                after, written = sequence, clock()
                yield f"id: {sequence}\nevent: {type}\ndata: {json.dumps(data)}\n\n"
            if over:
                yield "event: end\ndata: {}\n\n"
                return
            if clock() - written >= settings.AGENT_STREAM_HEARTBEAT_SECONDS:
                written = clock()
                yield ": ping\n\n"
            await asyncio.sleep(settings.AGENT_STREAM_POLL_SECONDS)
    finally:
        release(slot)
