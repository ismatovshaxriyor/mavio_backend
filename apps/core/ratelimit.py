"""Fixed-window counters in Redis. Without Redis the protected action is refused."""

import hashlib
import time

from django.core.cache import cache
from redis.exceptions import RedisError
from rest_framework import status
from rest_framework.exceptions import Throttled

from apps.core.errors import APIError


def hit(scope: str, identity: str, limit: int, window: int) -> None:
    """Count one attempt; raise Throttled above `limit` attempts per `window` seconds."""
    now = time.time()
    bucket = int(now // window)
    # The bucket is part of the key, so a counter that lost its expiry cannot block for ever.
    digest = hashlib.sha256(identity.encode()).hexdigest()
    key = f"ratelimit:{scope}:{digest}:{bucket}"
    try:
        cache.add(key, 0, window * 2)
        count = cache.incr(key)
    except (RedisError, ValueError):
        raise APIError(
            "service_unavailable",
            "Please try again in a moment.",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        ) from None
    if count > limit:
        raise Throttled(wait=max(1, (bucket + 1) * window - now))
