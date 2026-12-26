"""Settings and URL wiring that nothing else exercises yet."""

import importlib
import logging

from celery.signals import setup_logging
from django.conf import settings
from django.urls import clear_url_caches

import config.urls
from config import celery_app


def test_celery():
    conf = celery_app.conf
    assert conf.task_serializer == "json" and list(conf.accept_content) == ["json"]
    assert conf.timezone == "UTC" and conf.enable_utc
    assert {queue.name for queue in conf.task_queues} == {"ai", "publish", "default"}
    assert conf.task_default_queue == "default"
    assert conf.task_always_eager
    assert conf.result_backend is None
    assert [entry["task"] for entry in conf.beat_schedule.values()] == [
        "apps.core.tasks.cleanup",
        "apps.intelligence.tasks.fail_stale_syncs",
        "apps.usage.tasks.settle_expired_reservations",
        "apps.agent.tasks.recover_runs",
        "apps.publishing.tasks.tick",
        "apps.integrations.tasks.check_connections",
        "apps.reports.tasks.weekly_reports",
        "apps.agent.tasks.automate",
        *["apps.core.tasks.heartbeat"] * 3,
    ]
    assert setup_logging.receivers, "Celery would install handlers that skip redaction"
    assert logging.getLogger().handlers


def test_rest_defaults():
    rest = settings.REST_FRAMEWORK
    assert rest["DEFAULT_PERMISSION_CLASSES"] == [
        "rest_framework.permissions.IsAuthenticated",
        "apps.accounts.permissions.IsEmailVerified",
    ]
    assert rest["DEFAULT_RENDERER_CLASSES"] == ["rest_framework.renderers.JSONRenderer"]
    assert rest["NUM_PROXIES"] == 0


def test_cors_allows_only_listed_origins(client, settings):
    settings.CORS_ALLOWED_ORIGINS = ["http://app.example.com"]
    allowed = client.get("/api/v1/x", HTTP_ORIGIN="http://app.example.com")
    assert allowed["Access-Control-Allow-Origin"] == "http://app.example.com"
    assert allowed["Access-Control-Allow-Credentials"] == "true"
    refused = client.get("/api/v1/x", HTTP_ORIGIN="http://evil.example.com")
    assert "Access-Control-Allow-Origin" not in refused


def reload_urls():
    clear_url_caches()
    importlib.reload(config.urls)


def test_api_docs_exist_only_in_debug(client, settings):
    assert client.get("/api/schema/").status_code == 404
    assert client.get("/api/docs/").status_code == 404
    settings.DEBUG = True
    reload_urls()
    try:
        assert client.get("/api/schema/").status_code == 200
        assert client.get("/api/docs/").status_code == 200
    finally:
        settings.DEBUG = False
        reload_urls()
