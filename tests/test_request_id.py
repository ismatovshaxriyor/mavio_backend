import logging
import re

import pytest

from apps.core.logs import request_id_var

GENERATED = re.compile(r"[0-9a-f]{32}")


def test_accepts_a_well_formed_id(client):
    response = client.get("/healthz", HTTP_X_REQUEST_ID="abc-123-DEF")
    assert response["X-Request-ID"] == "abc-123-DEF"
    assert request_id_var.get() is None


@pytest.mark.parametrize(
    "incoming",
    [None, "", "short", "a" * 65, "has space 123", "new\nline-12345", '{"json":1}', "abcdefgh\n"],
)
def test_replaces_anything_else(client, incoming):
    headers = {} if incoming is None else {"HTTP_X_REQUEST_ID": incoming}
    response = client.get("/healthz", **headers)
    assert GENERATED.fullmatch(response["X-Request-ID"])


def test_django_request_log_carries_the_id(client, log_output):
    response = client.get("/nothing-here")
    entry = next(e for e in log_output() if e["logger"] == "django.request")
    assert entry["request_id"] == response["X-Request-ID"]
    assert entry["status_code"] == 404
    assert logging.getLogger("django.request").propagate
