"""Connecting a product to Telegram. Owners and admins only.

Telegram is asked outside the product lock; the answer is written under it, and only if nobody
changed the connection meanwhile (`revision`). No function here sends a message except
`test_post`, and that one only when a person asks.
"""

import re

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.agent import lifecycle
from apps.audit.models import Action, ActorType
from apps.audit.services import record
from apps.content import voiding
from apps.content.models import Content
from apps.core import crypto, ratelimit
from apps.core.errors import APIError
from apps.integrations import limits, telegram
from apps.integrations.models import ConnectionStatus as Status
from apps.integrations.models import TelegramConnection
from apps.notifications.models import Category
from apps.notifications.services import notify
from apps.products.locking import lock_product, product_write
from apps.products.models import ProductStatus
from apps.publishing.models import Publication
from apps.publishing.models import PublicationStatus as Sent
from apps.tasks import states
from apps.workspaces.access import accessible_products, get_product_or_404, require

_TOKEN = re.compile(r"[0-9]{1,20}:[A-Za-z0-9_-]{30,80}")
_USERNAME = re.compile(r"@[A-Za-z][A-Za-z0-9_]{3,31}")
_CHANNEL_ID = re.compile(r"-100[0-9]{5,15}")
TEST_TEXT = "Mavio connection check for {name} succeeded. Publishing permissions are active."
TEST_POSTS_PER_HOUR = 5
CHECK_ALL_PER_MINUTE = 2
# To a token that belongs to no bot Telegram can also answer 404: the token is part of the path.
_BAD_TOKEN = (401, 404)
_BAD = (Status.AUTH_FAILED, Status.PERMISSION_MISSING, Status.DEGRADED)


def _conflict(code, message, details=None):
    return APIError(code, message, status.HTTP_409_CONFLICT, details)


def _audit(product, action, summary, *, user=None, ip=None, metadata=None) -> None:
    record(
        product.workspace,
        action,
        actor=user,
        actor_type=ActorType.HUMAN if user else ActorType.SYSTEM,
        ip=ip,
        target=product,
        target_label=product.name,
        summary=f"{summary} ({product.name})",
        metadata=metadata,
        product=product,
    )


def _managed(user, product_id):
    """The product and its connection as they are now, for a call to Telegram."""
    product = get_product_or_404(user, product_id)
    require(product.membership, "integrations.manage")
    if product.status == ProductStatus.ARCHIVED:  # before anything is asked of Telegram
        with transaction.atomic():
            lock_product(product.pk)  # raises product_archived
    return product, TelegramConnection.objects.filter(product=product).first()


def _same(connection, seen) -> None:
    """Under the lock: the connection is still the one Telegram was asked about."""
    now = (connection.pk, connection.revision) if connection else None
    if now != ((seen.pk, seen.revision) if seen else None):
        raise _conflict("version_conflict", "The connection was changed meanwhile. Load it again.")


def _read_token(connection) -> str:
    if connection is None or not connection.token_encrypted:
        raise _conflict("bot_not_connected", "Connect a bot first.")
    try:
        return crypto.decrypt(connection.token_encrypted)
    except crypto.DecryptionError:
        raise _conflict("token_unreadable", "Enter the bot token again.") from None


def _telegram_failed(error) -> APIError:
    if error.status in _BAD_TOKEN:
        return APIError("token_rejected", "Telegram did not accept this bot token.")
    if error.kind == "refused":
        return APIError("channel_unavailable", "Telegram cannot show this channel to the bot.")
    return APIError(
        "telegram_unavailable",
        "Telegram did not answer. Try again shortly.",
        status.HTTP_503_SERVICE_UNAVAILABLE,
    )


def _can_post(member: dict) -> bool:
    if member.get("status") == "creator":
        return True
    return member.get("status") == "administrator" and member.get("can_post_messages") is True


@sensitive_variables()
def _channel(token, bot_id, chat) -> tuple[dict, bool]:
    """(the chat, whether the bot may post in it). `chat` is an id or a @username."""
    found = telegram.call(token, "getChat", {"chat_id": chat})
    if found.get("type") != "channel" or not isinstance(found.get("id"), int):
        raise APIError("not_a_channel", "This is not a Telegram channel.")
    member = telegram.call(token, "getChatMember", {"chat_id": found["id"], "user_id": bot_id})
    return found, _can_post(member)


@sensitive_variables()
def check(token, connection) -> tuple[str, str, dict | None]:
    """(status, failure code, the chat) as Telegram says now. Sends nothing."""
    try:
        bot = telegram.call(token, "getMe")
        if connection.channel_id is None:
            return Status.INCOMPLETE, "", None
        found, can_post = _channel(token, bot.get("id"), connection.channel_id)
    except telegram.TelegramError as error:
        if error.status in _BAD_TOKEN:
            return Status.AUTH_FAILED, "token_rejected", None
        if error.kind == "refused":
            return Status.PERMISSION_MISSING, "channel_unavailable", None
        return Status.DEGRADED, "unreachable", None
    except APIError:
        return Status.PERMISSION_MISSING, "channel_unavailable", None
    if not can_post:
        return Status.PERMISSION_MISSING, "cannot_post", found
    return Status.CONNECTED, "", found


def _set_channel(connection, chat) -> None:
    connection.channel_id = chat["id"]
    connection.channel_title = str(chat.get("title", ""))[:255]
    connection.channel_username = str(chat.get("username", ""))[:64]


def _set_status(connection, new_status, code) -> None:
    connection.status, connection.failure_code = new_status, code
    connection.checked_at = timezone.now()
    connection.failures = connection.failures + 1 if new_status in _BAD else 0
    if new_status == Status.CONNECTED:
        connection.verified_at = connection.checked_at


@sensitive_variables()
def save_token(user, product_id, *, ip, token) -> TelegramConnection:
    """A new or a replaced token. A working connection is kept if the new one fails."""
    _, seen = _managed(user, product_id)
    token = token.strip()
    if not _TOKEN.fullmatch(token):
        raise ValidationError({"token": ["This is not a bot token."]})
    try:
        bot = telegram.call(token, "getMe")
    except telegram.TelegramError as error:
        raise _telegram_failed(error) from None
    if bot.get("is_bot") is not True or not isinstance(bot.get("id"), int):
        raise APIError("token_rejected", "Telegram did not accept this bot token.")
    state = (Status.INCOMPLETE, "", None)
    if seen and seen.channel_id is not None:
        state = check(token, seen)
        working = bool(seen.token_encrypted) and seen.bot_id != bot["id"]
        if working and state[0] != Status.CONNECTED:
            raise _conflict(
                "new_bot_cannot_post",
                "The new bot cannot post in the channel. Add it as an administrator first.",
            )
    with product_write(user, product_id, "integrations.manage") as product:
        connection = TelegramConnection.objects.filter(product=product).first()
        _same(connection, seen)
        connection = connection or TelegramConnection(product=product)
        connection.token_encrypted = crypto.encrypt(token)
        connection.token_hint = crypto.mask(token)
        connection.bot_id = bot["id"]
        connection.bot_username = str(bot.get("username", ""))[:64]
        connection.bot_name = str(bot.get("first_name", ""))[:128]
        _set_status(connection, state[0], state[1])
        if state[2]:
            _set_channel(connection, state[2])
        connection.revision += 1
        connection.save()
        _audit(
            product,
            Action.TELEGRAM_TOKEN_SAVED,
            f"Saved the Telegram bot @{connection.bot_username}",
            user=user,
            ip=ip,
        )
    return connection


def _end_approvals(product, new_channel, *, user, ip, confirmed) -> int:
    """An approval is for one channel: those for another one end, and their posts wait for
    review again. A post that is out, or may be, is left as it is."""
    if Publication.objects.filter(product=product, status=Sent.DISPATCHING).exists():
        raise _conflict("publication_in_progress", "A post is being sent. Try again shortly.")
    posts = list(
        Content.objects.filter(product=product)
        .exclude(approval=None)
        .filter(Q(approval__channel_id__isnull=False) | Q(approval__scheduled_at__isnull=False))
        .exclude(approval__channel_id=new_channel)
        .exclude(publications__status__in=(Sent.PUBLISHED, Sent.UNCERTAIN))
        .select_related("approval__version")
        .order_by("number")
    )
    if posts and not confirmed:
        raise _conflict(
            "approvals_would_end",
            "Changing the channel ends approvals. Confirm to go on.",
            {"count": len(posts)},
        )
    for content in posts:
        voiding.void(product, content, user=user, ip=ip)
        content.submitted_version = content.current_version
        content.save(update_fields=["submitted_version", "updated_at"])
        if content.task_id:
            states.post_changed(product, content.task_id, user.full_name)
    return len(posts)


@sensitive_variables()
def save_channel(user, product_id, *, ip, channel, end_approvals=False) -> TelegramConnection:
    _, seen = _managed(user, product_id)
    token = _read_token(seen)
    channel = channel.strip()
    if _CHANNEL_ID.fullmatch(channel):
        chat = int(channel)
    elif _USERNAME.fullmatch(channel):
        chat = channel
    else:
        raise ValidationError({"channel": ["Enter @username or the channel id."]})
    try:
        found, can_post = _channel(token, seen.bot_id, chat)
    except telegram.TelegramError as error:
        raise _telegram_failed(error) from None
    changed = seen.channel_id is not None and seen.channel_id != found["id"]
    if changed and seen.status in (Status.CONNECTED, Status.DEGRADED) and not can_post:
        raise _conflict("cannot_post", "The bot may not post there. The old channel is kept.")
    with product_write(user, product_id, "integrations.manage") as product:
        connection = TelegramConnection.objects.filter(product=product).first()
        _same(connection, seen)
        ended = _end_approvals(product, found["id"], user=user, ip=ip, confirmed=end_approvals)
        _set_channel(connection, found)
        if can_post:
            _set_status(connection, Status.CONNECTED, "")
        else:
            _set_status(connection, Status.PERMISSION_MISSING, "cannot_post")
        connection.revision += 1
        connection.save()
        _audit(
            product,
            Action.TELEGRAM_CHANNEL_SAVED,
            f"Connected the Telegram channel {connection.channel_title}",
            user=user,
            ip=ip,
            metadata={"channel_id": connection.channel_id, "approvals_ended": ended},
        )
    return connection


def _record_check(connection_id, revision, outcome, *, user=None, ip=None) -> None:
    """Write what a check found, unless the connection changed since it was asked. A failure is
    told once: when the status turns bad, or, for an unreachable Telegram, the second time."""
    seen = TelegramConnection.objects.filter(pk=connection_id).only("product_id").first()
    if seen is None:
        return
    with transaction.atomic():
        product = lock_product(seen.product_id, allow_archived=True)
        connection = TelegramConnection.objects.filter(pk=connection_id, revision=revision).first()
        if connection is None:
            return
        before, state = connection.status, outcome[0]
        _set_status(connection, state, outcome[1])
        if outcome[2]:
            _set_channel(connection, outcome[2])
        connection.save()
        if user:
            _audit(
                product,
                Action.TELEGRAM_VERIFIED,
                "Checked the Telegram connection",
                user=user,
                ip=ip,
                metadata={"status": state},
            )
        elif before != state:
            _audit(
                product,
                Action.TELEGRAM_HEALTH_CHANGED,
                f"The Telegram connection is now {state}",
                metadata={"status": state},
            )
        if state == Status.DEGRADED:
            tell = connection.failures == 2
        else:
            tell = state in _BAD and before != state
        if tell:
            tell_broken(product, connection, exclude_user=user)


def tell_broken(product, connection, *, exclude_user=None) -> None:
    notify(
        product.workspace,
        Category.INTEGRATION,
        "The Telegram connection needs attention",
        f"{product.name}: {connection.failure_code.replace('_', ' ')}",
        product=product,
        permission="integrations.manage",
        exclude_user=exclude_user,
        target_type="telegram",
        target_id=connection.pk,
        dedupe_key="",
    )


@sensitive_variables()
def verify(user, product_id, *, ip) -> TelegramConnection:
    _, seen = _managed(user, product_id)
    token = _read_token(seen)
    _record_check(seen.pk, seen.revision, check(token, seen), user=user, ip=ip)
    return TelegramConnection.objects.get(pk=seen.pk)


@sensitive_variables()
def check_health(connection_id) -> None:
    """The periodic check: no user, nothing sent."""
    seen = TelegramConnection.objects.filter(pk=connection_id).exclude(token_encrypted="").first()
    if seen is None:
        return
    try:
        token = crypto.decrypt(seen.token_encrypted)
    except crypto.DecryptionError:
        _record_check(seen.pk, seen.revision, (Status.AUTH_FAILED, "token_unreadable", None))
        return
    _record_check(seen.pk, seen.revision, check(token, seen))


def check_all(membership) -> int:
    """Queue a check of every connection the member may see. Nothing is sent."""
    from apps.integrations.tasks import check_connection

    ratelimit.hit("health-check", str(membership.workspace_id), CHECK_ALL_PER_MINUTE, 60)
    ids = list(
        TelegramConnection.objects.filter(
            product__in=accessible_products(membership), product__status=ProductStatus.ACTIVE
        )
        .exclude(token_encrypted="")
        .values_list("pk", flat=True)
    )
    for connection_id in ids:
        check_connection.delay(str(connection_id))
    return len(ids)


@sensitive_variables()
def test_post(user, product_id, *, ip) -> dict:
    """One fixed message of ours, because a person asked for it."""
    with product_write(user, product_id, "integrations.manage") as product:
        connection = TelegramConnection.objects.filter(product=product).first()
        if connection is None or connection.status != Status.CONNECTED:
            raise _conflict("channel_not_connected", "Connect and check a channel first.")
        if lifecycle.is_paused(product):
            raise _conflict("agent_paused", "The agent of this product is paused.")
        if not telegram.sending_allowed():
            raise _conflict("sending_disabled", "Sending is switched off on this server.")
        token = _read_token(connection)
    ratelimit.hit("telegram-test", str(product.pk), TEST_POSTS_PER_HOUR, 60 * 60)
    if not limits.take(connection.channel_id):
        raise APIError("throttled", "Wait a second.", status.HTTP_429_TOO_MANY_REQUESTS)
    message_id = None
    try:
        sent = telegram.call(
            token,
            "sendMessage",
            {"chat_id": connection.channel_id, "text": TEST_TEXT.format(name=product.name)},
        )
        message_id = sent.get("message_id")
        outcome = "sent" if message_id else "uncertain"
    except telegram.TelegramError as error:
        outcome = {"unknown": "uncertain", "refused": "refused"}.get(error.kind, "not_sent")
    with transaction.atomic():
        _audit(
            product,
            Action.TELEGRAM_TEST_POST,
            "Sent a test message" if outcome == "sent" else "Tried to send a test message",
            user=user,
            ip=ip,
            metadata={"outcome": outcome, "message_id": message_id},
        )
    return {"outcome": outcome, "message_id": message_id}


def save_preferences(user, product_id, *, ip, days, window_from, window_to) -> TelegramConnection:
    with product_write(user, product_id, "integrations.manage") as product:
        connection = TelegramConnection.objects.filter(product=product).first()
        if connection is None:
            raise _conflict("bot_not_connected", "Connect a bot first.")
        connection.preferred_days = days
        connection.window_from, connection.window_to = window_from, window_to
        connection.save()
        _audit(
            product,
            Action.TELEGRAM_PREFERENCES_SAVED,
            "Saved publishing preferences",
            user=user,
            ip=ip,
        )
    return connection


def disconnect(user, product_id, *, ip, confirm) -> TelegramConnection:
    """The token is removed. Scheduled posts stay, and are blocked if their time comes first."""
    with product_write(user, product_id, "integrations.manage") as product:
        connection = TelegramConnection.objects.filter(product=product).first()
        if connection is None:
            raise _conflict("bot_not_connected", "Nothing is connected.")
        if confirm != product.name:
            raise ValidationError({"confirm": ["Type the product name."]})
        if Publication.objects.filter(product=product, status=Sent.DISPATCHING).exists():
            raise _conflict("publication_in_progress", "A post is being sent. Try again shortly.")
        connection.status, connection.failure_code = Status.DISCONNECTED, ""
        connection.token_encrypted = connection.token_hint = ""
        connection.failures = 0
        connection.revision += 1
        connection.save()
        _audit(product, Action.TELEGRAM_DISCONNECTED, "Disconnected Telegram", user=user, ip=ip)
    return connection
