import io
import json
import logging

import pytest
from django.core.cache import cache

from apps.ai import transport
from apps.core import safe_http
from apps.core.logs import JsonFormatter
from tests import ai_fake, local_site, telegram_fake
from tests.agent_helpers import fill_site


@pytest.fixture(autouse=True)
def _no_real_provider(request):
    """Nothing listens there. A test that loses its fake provider must not reach a real one, and
    because this is patched first, undoing a later patch leads back here."""
    if request.node.get_closest_marker("live"):
        yield
        return
    with pytest.MonkeyPatch.context() as patch:
        for adapter in transport.BASE_URLS:
            patch.setitem(transport.BASE_URLS, adapter, "http://127.0.0.1:9")
        yield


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


@pytest.fixture
def website(monkeypatch):
    """The product website of the analysis tests, reachable as site.test."""
    with local_site.serve() as site:
        fill_site(site)
        monkeypatch.setattr(safe_http, "DEFAULT_POLICY", site.policy())
        yield site


@pytest.fixture
def provider(db, monkeypatch, settings):
    """A fake AI provider that both model classes are routed to."""
    with ai_fake.serve() as server:
        ai_fake.connect("openai", server, monkeypatch, settings)
        yield server


@pytest.fixture
def bot_api(settings):
    """A fake Telegram that the product's requests go to."""
    with telegram_fake.serve() as server:
        settings.TELEGRAM_API_URL = server.url
        yield server
