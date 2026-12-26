"""Skips a model that has just failed several times. Without Redis nothing is skipped."""

from django.core.cache import cache
from redis.exceptions import RedisError

FAILURES = 3
SECONDS = 60


def _key(model_pk) -> str:
    return f"ai:failures:{model_pk}"


def is_open(model_pk) -> bool:
    try:
        return (cache.get(_key(model_pk)) or 0) >= FAILURES
    except RedisError:
        return False


def failed(model_pk) -> None:
    try:
        cache.add(_key(model_pk), 0, SECONDS)
        cache.incr(_key(model_pk))
    except (RedisError, ValueError):
        pass


def succeeded(model_pk) -> None:
    try:
        cache.delete(_key(model_pk))
    except RedisError:
        pass
