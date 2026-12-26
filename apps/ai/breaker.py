"""Skips what has just failed: a model after several outages, and at once a refused or exhausted
credential or a missing model, for longer. Without Redis nothing is skipped."""

from django.core.cache import cache
from redis.exceptions import RedisError

FAILURES = 3
SECONDS = 60
# Only an administrator can put a refused key or a missing model right.
REFUSED_SECONDS = 5 * 60


def _key(pk) -> str:
    """Model and credential ids are random UUIDs, so one key space serves both."""
    return f"ai:failures:{pk}"


def is_open(pk) -> bool:
    try:
        return (cache.get(_key(pk)) or 0) >= FAILURES
    except RedisError:
        return False


def failed(model_pk) -> None:
    try:
        cache.add(_key(model_pk), 0, SECONDS)
        cache.incr(_key(model_pk))
    except (RedisError, ValueError):
        pass


def trip(pk) -> None:
    """Skip at once: a credential that was refused, or a model that does not exist."""
    try:
        cache.set(_key(pk), FAILURES, REFUSED_SECONDS)
    except RedisError:
        pass


def succeeded(*pks) -> None:
    """Forget what is known, also when an administrator has changed the model or credential."""
    try:
        cache.delete_many([_key(pk) for pk in pks])
    except RedisError:
        pass


def forget_credential(credential) -> None:
    succeeded(credential.pk, *credential.models.values_list("pk", flat=True))
