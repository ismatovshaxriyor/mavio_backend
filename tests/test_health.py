import pytest
from django.db import OperationalError, connection


def test_healthz_needs_no_database_or_login(client):
    # No django_db mark: any query would fail the test.
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.django_db
def test_readyz_with_real_dependencies(client):
    response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"database": "ok", "redis": "ok"}}


def assert_not_ready(response, database, redis):
    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "not_ready"
    assert error["details"] == {"database": database, "redis": redis}


@pytest.mark.django_db
def test_readyz_without_redis(client, settings):
    settings.REDIS_URL = "redis://:topsecret@127.0.0.1:1/0"
    response = client.get("/readyz")
    assert_not_ready(response, "ok", "failed")
    assert b"127.0.0.1" not in response.content
    assert b"topsecret" not in response.content


def test_readyz_without_database(client, monkeypatch):
    def fail():
        raise OperationalError('connection to server at "db.internal", port 5433 failed')

    monkeypatch.setattr(connection, "cursor", fail)
    response = client.get("/readyz")
    assert_not_ready(response, "failed", "ok")
    assert b"db.internal" not in response.content
    assert b"5433" not in response.content


@pytest.mark.parametrize("path", ["/healthz", "/readyz"])
def test_probes_are_read_only(client, path):
    assert client.post(path).status_code == 405
