import io
import json
import logging

import pytest
from django.core.cache import cache

from apps.core.logs import JsonFormatter


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()


@pytest.fixture
def log_output():
    """Capture what the configured stdout handler really writes, filters included."""
    handler = next(
        h for h in logging.getLogger().handlers if isinstance(h.formatter, JsonFormatter)
    )
    buffer = io.StringIO()
    previous = handler.setStream(buffer)

    def entries():
        return [json.loads(line) for line in buffer.getvalue().splitlines()]

    entries.raw = buffer.getvalue
    yield entries
    handler.setStream(previous)


@pytest.fixture
def deliver(django_capture_on_commit_callbacks):
    """`with deliver():` runs what was queued for after the commit, emails included."""
    return lambda: django_capture_on_commit_callbacks(execute=True)


@pytest.fixture(autouse=True)
def private_files(settings, tmp_path):
    """Uploads of a test go to its own directory."""
    root = tmp_path / "private"
    private = {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": str(root)},
    }
    settings.STORAGES = {**settings.STORAGES, "private": private}
    return root
