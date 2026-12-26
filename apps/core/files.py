"""Private files: stored under random names and only ever served through an authorised view."""

import logging
import uuid
from contextlib import contextmanager
from contextvars import ContextVar

from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.db import transaction

logger = logging.getLogger(__name__)
# Files written by the current `discard_on_rollback` block and not committed yet.
_uncommitted: ContextVar[list | None] = ContextVar("uncommitted_files", default=None)


def storage():
    return storages["private"]


@contextmanager
def discard_on_rollback():
    """Remove the files saved inside if the block raises, so that no file lacks its row.

    Django has no rollback hook: put this around the outermost transaction that can still fail.
    Nested blocks leave the decision to the outer one. Also works as a decorator.
    """
    if _uncommitted.get() is not None:
        yield
        return
    names = []
    token = _uncommitted.set(names)
    try:
        yield
    except BaseException:
        _delete(names)
        raise
    finally:
        _uncommitted.reset(token)


def save(folder: str, suffix: str, content: bytes) -> str:
    """Call inside a transaction, within `discard_on_rollback`."""
    names = _uncommitted.get()
    if names is None:
        raise RuntimeError("files.save needs discard_on_rollback")
    name = storage().save(f"{folder}/{uuid.uuid4().hex}{suffix}", ContentFile(content))
    names.append(name)
    # Once committed the file stays, whatever fails afterwards.
    transaction.on_commit(lambda: names.remove(name), robust=True)
    return name


def _delete(names):
    for name in names:
        try:
            storage().delete(name)
        except OSError:
            logger.exception("Could not delete a stored file")


def delete_on_commit(*names: str) -> None:
    """Remove files only once the rows that point at them are gone for good."""
    names = [name for name in names if name]
    if names:
        transaction.on_commit(lambda: _delete(names), robust=True)
