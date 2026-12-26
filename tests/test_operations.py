"""What the operator has: the monitor, key rotation and the optional error address."""

import json
import logging
import time
from datetime import timedelta
from io import StringIO

import pytest
from cryptography.fernet import Fernet
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from apps.core import crypto, errorhook, monitor
from apps.core.tasks import heartbeat
from apps.integrations.models import TelegramConnection
from tests.agent_helpers import world
from tests.report_helpers import publication

pytestmark = pytest.mark.django_db


def ran(*args):
    out, failed = StringIO(), False
    try:
        call_command("monitor", *args, stdout=out)
    except SystemExit as error:
        failed = bool(error.code)
    return failed, {row["check"]: row for row in map(json.loads, out.getvalue().splitlines())}


def beats():
    for queue in monitor.QUEUES:
        heartbeat(queue)


def test_a_quiet_system_passes(settings, tmp_path):
    settings.BACKUP_DIR = str(tmp_path)
    (tmp_path / "last-success").write_text("now")
    beats()

    failed, found = ran()

    assert not failed, found
    assert {"database", "heartbeat_publish", "stuck_runs", "backup"} <= set(found)


def test_a_silent_worker_and_an_uncertain_post_are_named(settings):
    _, _, product = world()
    publication(product, timezone.now() - timedelta(hours=1), status="uncertain")
    beats()
    cache.set("heartbeat:publish", time.time() - 3600, None)

    failed, found = ran()

    assert failed
    assert [name for name, row in found.items() if not row["ok"]] == [
        "heartbeat_publish",
        "uncertain_publications",
    ]


@pytest.mark.parametrize(
    "files, ok",
    [((), False), (("last-success",), True), (("last-success", "last-failure"), False)],
)
def test_the_last_backup_is_watched(tmp_path, files, ok):
    for name in files:
        (tmp_path / name).write_text("x")

    assert monitor.backups(str(tmp_path))["ok"] is ok


def test_secrets_move_to_the_new_key(settings):
    _, _, product = world()
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    settings.FERNET_KEYS = [old]
    row = TelegramConnection.objects.create(
        product=product, status="incomplete", token_encrypted=crypto.encrypt("the-token")
    )

    settings.FERNET_KEYS = [new]
    with pytest.raises(CommandError):
        call_command("rotate_secrets", stdout=StringIO())
    settings.FERNET_KEYS = [new, old]
    call_command("rotate_secrets", stdout=StringIO())

    settings.FERNET_KEYS = [new]
    row.refresh_from_db()
    assert crypto.decrypt(row.token_encrypted) == "the-token"


def test_the_error_address_gets_no_secret_and_no_trace(monkeypatch):
    sent = []
    handler = errorhook.WebhookHandler("https://errors.example.com/hook")
    monkeypatch.setattr(handler, "_post", sent.append)
    monkeypatch.setattr(
        errorhook.threading,
        "Thread",
        lambda target, args, daemon: type("T", (), {"start": lambda self: target(*args)})(),
    )
    logger = logging.getLogger("tests.errorhook")
    logger.addHandler(handler)
    try:
        for _ in range(2):
            try:
                raise ValueError("private words")
            except ValueError:
                logger.exception("Failed with sk-abcdefgh12345678")
    finally:
        logger.removeHandler(handler)

    [body] = sent
    assert body["exception"] == "ValueError"
    assert "sk-abcdefgh" not in str(body) and "private words" not in str(body)


def test_the_proxy_refuses_before_it_forwards():
    """Outside `route`, Caddy sorts directives itself and forwards first: the refusals would be
    dead, and the admin open to everybody. This reads the file; it does not run Caddy."""
    from pathlib import Path

    text = (Path(__file__).parent.parent / "deploy" / "Caddyfile").read_text()
    api = text.split("{$API_HOST} {")[1].split("\n}")[0]
    before, inside = api.split("\troute {")
    inside = inside.split("\n\t}")[0]

    assert not [line for line in before.splitlines() if "respond" in line.split("#")[0]]
    forward = inside.index("reverse_proxy")
    for refusal in ("respond @links 404", "respond /readyz 404", "respond @outsiders 404"):
        assert inside.index(refusal) < forward
