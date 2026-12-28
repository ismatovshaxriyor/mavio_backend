"""The copy of the nightly backup in Telegram, against a Bot API that runs in the test."""

import io
import sys
from datetime import timedelta

import pytest
from django.core.management import CommandError, call_command
from django.test import Client
from django.utils import timezone

from apps.core import backup_delivery, monitor
from apps.core.models import BackupDelivery
from tests.helpers import make_user
from tests.product_helpers import BOT_TOKEN
from tests.telegram_fake import ok, refuse

pytestmark = pytest.mark.django_db
NAME = "mavio-20270110T020500Z.backup"
ADD = "/admin/core/backupdelivery/add/"
ME = {"id": 77, "type": "private", "first_name": "Operator"}
OTHER = {"id": 88, "type": "private", "first_name": "Stranger"}


def wrote(*chats):
    return ok([{"update_id": n, "message": {"chat": chat}} for n, chat in enumerate(chats)])


def staff(email, **rights):
    user = make_user(email)
    for name, value in {"is_staff": True, **rights}.items():
        setattr(user, name, value)
    user.save()
    return user


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    waits = []
    monkeypatch.setattr(backup_delivery.time, "sleep", waits.append)
    return waits


@pytest.fixture
def telegram(bot_api):
    return bot_api


@pytest.fixture
def operator():
    client = Client()
    client.force_login(staff("op@example.com", is_superuser=True))
    return client


@pytest.fixture
def ready(telegram):
    delivery = BackupDelivery()
    backup_delivery.set_token(delivery, BOT_TOKEN)
    delivery.chat_id, delivery.chat_name = "77", "Operator"
    delivery.watched_from = timezone.now()
    delivery.save()
    telegram.requests.clear()
    return delivery


def send(monkeypatch, content, size=None, name=NAME):
    stdin = io.TextIOWrapper(io.BufferedReader(io.BytesIO(content)))
    monkeypatch.setattr(sys, "stdin", stdin)
    out = io.StringIO()
    call_command("send_backup", name, str(len(content) if size is None else size), stdout=out)
    return out.getvalue()


def files(telegram):
    """(file name, content) of every document that arrived."""
    found = []
    for _, body in telegram.calls("sendDocument"):
        head, _, rest = body.partition(b"Content-Type: application/octet-stream\r\n\r\n")
        name = head.rsplit(b'filename="', 1)[1].split(b'"')[0].decode()
        found.append((name, rest.rsplit(b"\r\n--", 1)[0]))
    return found


def test_the_token_is_all_that_has_to_be_entered(telegram, operator, monkeypatch):
    telegram.script["getUpdates"] = wrote(ME, ME)
    page = operator.post(ADD, {"token": BOT_TOKEN, "enabled": "on"}, follow=True)
    delivery = BackupDelivery.objects.get()
    assert (delivery.chat_id, delivery.chat_name, delivery.last_error) == ("77", "Operator", "")
    assert len(telegram.calls("sendMessage")) == 1
    assert "Sent" in send(monkeypatch, b"MAVIOBK1data")
    assert files(telegram) == [(NAME, b"MAVIOBK1data")]
    change = operator.get(f"/admin/core/backupdelivery/{delivery.pk}/change/")
    for shown in (page, change):
        assert BOT_TOKEN not in shown.content.decode()
    assert BOT_TOKEN not in delivery.token_encrypted
    assert operator.get(ADD).status_code == 403  # one is enough


def test_a_chat_that_is_not_known_yet_is_found_when_the_first_backup_goes(
    telegram, operator, monkeypatch
):
    telegram.script["getUpdates"] = [ok([]), wrote(ME)]
    page = operator.post(ADD, {"token": BOT_TOKEN, "enabled": "on"}, follow=True)
    assert "press Start" in page.content.decode()
    assert not monitor.backup_copy()["ok"]
    send(monkeypatch, b"MAVIOBK1x")
    assert BackupDelivery.objects.get().chat_id == "77" and monitor.backup_copy()["ok"]


def test_with_several_chats_a_person_says_which(telegram, operator, monkeypatch):
    telegram.script["getUpdates"] = wrote(ME, OTHER)
    page = operator.post(ADD, {"token": BOT_TOKEN, "enabled": "on"}, follow=True)
    assert "Several chats" in page.content.decode()
    with pytest.raises(CommandError, match="Several"):
        send(monkeypatch, b"MAVIOBK1x")
    assert not files(telegram)


def test_a_token_that_telegram_does_not_know_is_not_stored(telegram, operator):
    telegram.script["getMe"] = refuse(401, "Unauthorized")
    page = operator.post(ADD, {"token": BOT_TOKEN, "enabled": "on"})
    assert "does not accept this token" in page.content.decode()
    assert BOT_TOKEN not in page.content.decode() and not BackupDelivery.objects.exists()


def test_only_a_superuser_sees_it(telegram, ready):
    client = Client()
    client.force_login(staff("staff@example.com"))
    assert client.get("/admin/core/backupdelivery/").status_code == 403


def test_a_large_backup_goes_in_parts_that_join_again(telegram, ready, monkeypatch, quick):
    monkeypatch.setattr(backup_delivery, "PART", 10)
    content = b"MAVIOBK1" + bytes(range(100, 117))
    send(monkeypatch, content)
    names = [name for name, _ in files(telegram)]
    assert names == [f"{NAME}.01of03", f"{NAME}.02of03", f"{NAME}.03of03"] == sorted(names)
    assert b"".join(part for _, part in files(telegram)) == content
    assert quick == [1, 1]


@pytest.mark.parametrize(
    ("trouble", "waited"),
    [
        (refuse(429, "Too Many Requests", retry_after=7), 7),
        (refuse(429, "Too Many Requests", retry_after=9000), 60),
        ((502, {}), 3),
        ("drop", 3),
        ("garbage", 3),
    ],
)
def test_what_may_pass_is_tried_again(telegram, ready, monkeypatch, quick, trouble, waited):
    telegram.script["sendDocument"] = [trouble]
    send(monkeypatch, b"MAVIOBK1x")
    assert quick == [waited] and len(files(telegram)) == 2
    assert BackupDelivery.objects.get().last_error == ""


@pytest.mark.parametrize(
    ("answer", "tries", "words"),
    [
        (refuse(403, "bot was blocked by the user"), 1, "blocked"),
        (refuse(400, "chat not found"), 1, "chat not found"),
        (refuse(401, "Unauthorized"), 1, "does not accept"),
        ((500, {}), 4, "did not answer"),
    ],
)
def test_a_copy_that_fails_is_told_and_a_later_one_clears_it(
    telegram, ready, monkeypatch, answer, tries, words
):
    telegram.script["sendDocument"] = answer
    with pytest.raises(CommandError, match=words):
        send(monkeypatch, b"MAVIOBK1x")
    assert len(files(telegram)) == tries
    found = monitor.backup_copy()
    assert not found["ok"] and words in found["detail"] and BOT_TOKEN not in str(found)
    telegram.script.clear()
    send(monkeypatch, b"MAVIOBK1x")
    assert monitor.backup_copy()["ok"]


def test_nothing_but_an_encrypted_backup_leaves(telegram, ready, monkeypatch):
    for content, name in ((b"PGDMP plain dump", NAME), (b"MAVIOBK1x", ".env.prod")):
        with pytest.raises(CommandError):
            send(monkeypatch, content, name=name)
    assert not telegram.requests


def test_a_file_that_ends_early_is_a_failure(telegram, ready, monkeypatch):
    with pytest.raises(CommandError, match="ended early"):
        send(monkeypatch, b"MAVIOBK1x", size=500)
    assert not monitor.backup_copy()["ok"]


def test_it_is_quiet_until_it_is_set_up_and_after_it_is_turned_off(telegram, ready, monkeypatch):
    BackupDelivery.objects.update(enabled=False)
    assert "No copy is set up" in send(monkeypatch, b"MAVIOBK1x")
    assert monitor.backup_copy()["ok"] and not telegram.requests
    BackupDelivery.objects.all().delete()
    assert "No copy is set up" in send(monkeypatch, b"MAVIOBK1x")


def test_a_night_without_a_copy_is_noticed(ready):
    assert monitor.backup_copy()["ok"]
    BackupDelivery.objects.update(watched_from=timezone.now() - timedelta(hours=27))
    assert not monitor.backup_copy()["ok"]
    BackupDelivery.objects.update(last_sent_at=timezone.now())
    assert monitor.backup_copy()["ok"]


def test_customers_posts_stay_held_back(telegram, ready, monkeypatch, settings):
    """The switch for sending holds posts, not the operators' own copies."""
    settings.TELEGRAM_SENDING = False
    monkeypatch.setattr(backup_delivery.telegram, "sending_allowed", lambda: False)
    with pytest.raises(backup_delivery.telegram.TelegramError):
        backup_delivery.telegram.call(BOT_TOKEN, "sendMessage", {})
    assert "Sent" in send(monkeypatch, b"MAVIOBK1x")
