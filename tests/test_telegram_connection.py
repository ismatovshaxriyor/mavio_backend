"""Connecting Telegram, what the token never touches, and the periodic check."""

import logging
import traceback

import pytest

from apps.audit.models import AuditEvent
from apps.content import approval, services
from apps.content.models import Content
from apps.integrations import services as integrations
from apps.integrations import telegram
from apps.integrations.models import TelegramConnection
from apps.integrations.tasks import check_connections
from apps.notifications.models import Notification
from apps.publishing.models import Publication
from tests.agent_helpers import url, world
from tests.helpers import add_member, assert_error, client_for
from tests.product_helpers import BOT_TOKEN, CHANNEL_ID, connect_channel
from tests.telegram_fake import ADMIN, BOT, CHAT, ok, refuse

pytestmark = pytest.mark.django_db
TG = "/integrations/telegram"
SECRET = BOT_TOKEN.split(":")[1]
OTHER_TOKEN = "987654321:AAHotherTOKENotherTOKENotherTOKEN-xyz_2"


class _Everything(logging.Handler):
    """Also what the silenced loggers would have written, at every level."""

    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())
        if record.exc_info:
            self.lines += traceback.format_exception(*record.exc_info)


@pytest.fixture
def every_log():
    handler = _Everything()
    names = [""] + [
        name
        for name, logger in logging.root.manager.loggerDict.items()
        if isinstance(logger, logging.Logger)
    ]
    loggers = [logging.getLogger(name) for name in names]
    before = [(logger.level, logger.propagate, logger.disabled) for logger in loggers]
    for logger in loggers:
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
        logger.disabled = False
    yield handler.lines
    for logger, (level, propagate, disabled) in zip(loggers, before, strict=True):
        logger.removeHandler(handler)
        logger.setLevel(level)
        logger.propagate, logger.disabled = propagate, disabled


def connect(client, product):
    for path, body in (("token", {"token": BOT_TOKEN}), ("channel", {"channel": "@test_channel"})):
        response = client.put(url(product, f"{TG}/{path}"), body)
        assert response.status_code == 200, response.content
    return response.json()


def test_the_steps_of_the_setup(bot_api):
    owner, client, product = world()
    assert client.get(url(product, TG)).json()["status"] == "not_connected"
    state = connect(client, product)
    assert state["status"] == "connected"
    assert state["bot"] == {
        "name": "Test bot",
        "username": "mavio_test_bot",
        "token_hint": f"••••{BOT_TOKEN[-4:]}",
    }
    # The id Telegram returned, not the typed name.
    assert state["channel"]["id"] == str(CHANNEL_ID)
    assert client.post(url(product, f"{TG}/verify")).json()["status"] == "connected"
    assert bot_api.sent() == []  # nothing is sent by connecting or checking
    days = {"days": ["thu", "tue"], "window_from": "09:00", "window_to": "11:30"}
    saved = client.put(url(product, f"{TG}/preferences"), days).json()["preferences"]
    assert saved["days"] == ["tue", "thu"]
    sent = client.post(url(product, f"{TG}/test-post")).json()
    assert sent["outcome"] == "sent" and sent["message_id"]
    [(method, body)] = bot_api.sent()
    assert method == "sendMessage"
    assert b"Mavio connection check for LaunchKit succeeded" in body
    actions = [e["action"] for e in client.get(url(product, f"{TG}/activity")).json()["results"]]
    assert set(actions) == {
        "telegram.token_saved",
        "telegram.channel_saved",
        "telegram.verified",
        "telegram.preferences_saved",
        "telegram.test_post",
    }
    assert_error(
        client.post(url(product, f"{TG}/disconnect"), {"confirm": "x"}), 400, "validation_error"
    )
    gone = client.post(url(product, f"{TG}/disconnect"), {"confirm": "LaunchKit"}).json()
    assert gone["status"] == "disconnected" and gone["bot"] is None
    row = TelegramConnection.objects.get()
    assert row.token_encrypted == "" and row.channel_id == CHANNEL_ID


def test_only_owners_and_admins_change_the_connection(bot_api):
    owner, client, product = world()
    connect(client, product)
    editor = client_for(add_member(product.workspace, "e@example.com", "editor").user)
    assert editor.get(url(product, TG)).json()["bot"]["token_hint"] is None
    for method, path in (
        ("put", "token"),
        ("put", "channel"),
        ("post", "verify"),
        ("post", "test-post"),
        ("post", "disconnect"),
    ):
        response = getattr(editor, method)(url(product, f"{TG}/{path}"), {})
        assert_error(response, 403, "permission_denied")
    assert editor.get(url(product, f"{TG}/activity")).json()["results"] == []


def test_the_token_reaches_nothing_but_telegram(bot_api, every_log, settings, monkeypatch):
    owner, client, product = world()
    responses = []

    def call(method, path, body=None):
        responses.append(getattr(client, method)(url(product, TG + path), body))

    call("put", "/token", {"token": BOT_TOKEN})
    call("put", "/channel", {"channel": "@test_channel"})
    call("post", "/test-post")
    for planned in (refuse(401), "garbage", "drop", (500, {"ok": False})):
        bot_api.script = {name: planned for name in ("getMe", "getChat", "sendMessage")}
        call("post", "/verify")
        call("put", "/token", {"token": BOT_TOKEN})
    monkeypatch.setattr(telegram, "TIMEOUT", {"connect": 0.2, "read": 0.2, "write": 0.2})
    bot_api.script = {"getMe": "silent"}
    call("put", "/token", {"token": BOT_TOKEN})
    settings.TELEGRAM_API_URL = "http://127.0.0.1:9"  # nobody listens
    call("put", "/token", {"token": BOT_TOKEN})
    call("put", "/token", {"token": "not a token " + SECRET})
    call("get", "")
    call("get", "/activity")

    errors = []
    for planned in (BOT_TOKEN, "bad url " + BOT_TOKEN):
        try:
            telegram.call(planned, "getMe")
        except telegram.TelegramError as error:
            errors += traceback.format_exception(error)
            errors += [repr(error), str(error.__context__), str(error.__cause__), error.detail]

    assert any(path.startswith(f"/bot{BOT_TOKEN}/") for path, _, _ in bot_api.requests)
    seen = "\n".join(
        [r.content.decode() for r in responses]
        + every_log
        + errors
        + [f"{e.summary} {e.metadata} {e.target_label}" for e in AuditEvent.objects.all()]
        + [f"{n.title} {n.body}" for n in Notification.objects.all()]
        + [str(TelegramConnection.objects.values().get())]
    )
    assert every_log and SECRET not in seen


def test_real_telegram_is_never_sent_to_when_sending_is_off(settings, monkeypatch):
    settings.TELEGRAM_API_URL = "https://api.telegram.org"

    def never(*args):
        raise AssertionError("a request was about to leave")

    monkeypatch.setattr(telegram, "_request", never)
    assert settings.TELEGRAM_SENDING is False and not telegram.sending_allowed()
    for method in ("sendMessage", "sendPhoto"):
        with pytest.raises(telegram.TelegramError) as caught:
            telegram.call(BOT_TOKEN, method, {"chat_id": CHANNEL_ID})
        assert caught.value.kind == "not_sent"
    settings.TELEGRAM_SENDING = True
    assert telegram.sending_allowed()


def test_what_is_not_a_channel_and_a_bot_that_may_not_post(bot_api):
    owner, client, product = world()
    assert_error(
        client.put(url(product, f"{TG}/channel"), {"channel": "@test_channel"}),
        409,
        "bot_not_connected",
    )
    client.put(url(product, f"{TG}/token"), {"token": BOT_TOKEN})
    bot_api.script["getChat"] = ok({**CHAT, "type": "supergroup"})
    assert_error(
        client.put(url(product, f"{TG}/channel"), {"channel": "@a_group"}), 400, "not_a_channel"
    )
    bot_api.script = {"getChatMember": ok({**ADMIN, "can_post_messages": False})}
    state = client.put(url(product, f"{TG}/channel"), {"channel": "@test_channel"}).json()
    assert state["status"] == "permission_missing" and state["failure_code"] == "cannot_post"
    assert_error(client.post(url(product, f"{TG}/test-post")), 409, "channel_not_connected")


def _scheduled(owner, product):
    from django.utils import timezone

    content = services.create(owner, product.pk, title="Post", body="A short note.")
    approval.approve(
        owner,
        product.pk,
        content.pk,
        ip=None,
        version=1,
        scheduled_at=timezone.now() + timezone.timedelta(days=1),
    )
    return Content.objects.get(pk=content.pk)


def test_another_channel_ends_approvals_and_the_same_bot_keeps_them(bot_api):
    owner, client, product = world()
    connect(client, product)
    post = _scheduled(owner, product)
    assert post.approval.channel_id == CHANNEL_ID

    client.put(url(product, f"{TG}/token"), {"token": BOT_TOKEN})
    assert Content.objects.get().approval_id == post.approval_id

    bot_api.script["getChat"] = ok({**CHAT, "id": CHANNEL_ID - 1})
    body = {"channel": "@another_one"}
    refused = client.put(url(product, f"{TG}/channel"), body)
    assert_error(refused, 409, "approvals_would_end")
    assert refused.json()["error"]["details"] == {"count": 1}
    assert TelegramConnection.objects.get().channel_id == CHANNEL_ID

    response = client.put(url(product, f"{TG}/channel"), {**body, "end_approvals": True})
    assert response.status_code == 200, response.content
    seen = client.get(url(product, f"/content/{post.pk}")).json()
    assert seen["status"] == "needs_review" and seen["approval"] is None
    assert Publication.objects.get().status == "cancelled"


def test_a_new_bot_that_cannot_post_leaves_the_working_one(bot_api):
    owner, client, product = world()
    connect(client, product)
    bot_api.script = {
        "getMe": ok({**BOT, "id": 987654321}),
        "getChatMember": ok({"status": "left"}),
    }
    assert_error(
        client.put(url(product, f"{TG}/token"), {"token": OTHER_TOKEN}), 409, "new_bot_cannot_post"
    )
    row = TelegramConnection.objects.get()
    assert row.status == "connected" and row.token_hint.endswith(BOT_TOKEN[-4:])


def _checked_again(deliver):
    TelegramConnection.objects.update(checked_at=None)
    with deliver():
        check_connections()
    return TelegramConnection.objects.get()


def test_a_failing_check_notifies_once_and_sends_nothing(bot_api, deliver):
    owner, _, product = world()
    connect_channel(product)
    bot_api.script["getMe"] = refuse(401)
    for _ in range(3):
        assert _checked_again(deliver).status == "auth_failed"
    assert Notification.objects.filter(category="integration").count() == 1

    bot_api.script = {}
    assert _checked_again(deliver).status == "connected"
    bot_api.script["getMe"] = "drop"
    assert _checked_again(deliver).status == "degraded"
    assert Notification.objects.filter(category="integration").count() == 1  # once may be chance
    _checked_again(deliver)
    _checked_again(deliver)
    assert Notification.objects.filter(category="integration").count() == 2
    assert bot_api.sent() == []


@pytest.mark.parametrize("status", [401, 404])
def test_a_token_of_no_bot_is_said_to_be_wrong(bot_api, status):
    _, client, product = world()
    bot_api.script["getMe"] = refuse(status)
    path = url(product, "/integrations/telegram/token")
    assert_error(client.put(path, {"token": BOT_TOKEN}), 400, "token_rejected")


def test_a_check_overtaken_by_a_change_is_thrown_away(bot_api):
    owner, _, product = world()
    row = connect_channel(product)
    integrations.disconnect(owner, product.pk, ip=None, confirm=product.name)
    integrations._record_check(row.pk, row.revision, ("connected", "", None))
    assert TelegramConnection.objects.get().status == "disconnected"
