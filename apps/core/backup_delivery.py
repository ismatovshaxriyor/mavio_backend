"""Copies of the nightly backup in a Telegram chat of the operators (docs/RUNBOOK.md).

scripts/backup.py hands the encrypted file to `manage.py send_backup`. A bot may send a file of
50 MB and fetch one of 20 MB, so a larger backup goes in parts that are joined with `cat`.
"""

import time
from math import ceil

from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from apps.core import crypto
from apps.core.models import BackupDelivery
from apps.integrations import telegram

PART = 19_000_000
MAX_PARTS = 99
TRIES = 4
LONGEST_WAIT = 60  # seconds that Telegram may ask for between two tries


class DeliveryError(Exception):
    """In words for the operator; never holds the token."""


_WORDS = {
    "refused": "Telegram refused: {detail}",
    "rate_limited": "Telegram asks to wait.",
    "not_sent": "Telegram cannot be reached.",
    "unknown": "Telegram did not answer as expected.",
}


def _failed(error: telegram.TelegramError) -> DeliveryError:
    if error.status in (401, 404):
        return DeliveryError("Telegram does not accept this token.")
    return DeliveryError(_WORDS[error.kind].format(detail=error.detail or error.status))


@sensitive_variables()
def _call(token, method, fields=None, **options) -> dict | list:
    """Tried again after anything but a refusal: a copy that arrives twice does no harm."""
    for left in reversed(range(TRIES)):
        failure = None
        try:
            return telegram.call(token, method, fields, own=True, **options)
        except telegram.TelegramError as error:
            failure = error
        if failure.kind == "refused" or failure.status == 404 or not left:
            break
        time.sleep(min(failure.retry_after or 3, LONGEST_WAIT))
    raise _failed(failure)


@sensitive_variables()
def set_token(delivery: BackupDelivery, token: str) -> None:
    """Asks Telegram whose it is. Another bot has other chats, so the chat is found anew."""
    bot = _call(token, "getMe")
    delivery.token_encrypted = crypto.encrypt(token)
    delivery.token_last4 = crypto.mask(token)
    delivery.bot_name = f"@{bot.get('username', '')}"[:100]
    delivery.chat_id = delivery.chat_name = delivery.last_error = ""


def _name(chat: dict) -> str:
    names = (chat.get("title"), chat.get("first_name"), chat.get("last_name"))
    name = " ".join(filter(None, names)) or str(chat["id"])
    return f"{name} (@{chat['username']})" if chat.get("username") else name


@sensitive_variables()
def find_chat(delivery: BackupDelivery) -> None:
    """The one chat that wrote to the bot. With several, a person says which: anybody can write
    to a bot, and the copies must not go to whoever did."""
    token = crypto.decrypt(delivery.token_encrypted)
    if delivery.chat_id:
        chat = _call(token, "getChat", {"chat_id": delivery.chat_id})
        delivery.chat_name = _name(chat)[:200]
        return
    chats = {}
    for update in _call(token, "getUpdates", {"limit": 100}):
        for kind in ("message", "my_chat_member", "channel_post"):
            chat = (update.get(kind) or {}).get("chat")
            if isinstance(chat, dict) and "id" in chat:
                chats[chat["id"]] = chat
    if not chats:
        raise DeliveryError(
            f"Nobody has written to {delivery.bot_name} in the last day. Open it in Telegram, "
            "press Start, then save here again."
        )
    if len(chats) > 1:
        listed = ", ".join(f"{_name(chat)}: {pk}" for pk, chat in list(chats.items())[:5])
        raise DeliveryError(f"Several chats wrote to the bot. Enter the right chat id: {listed}")
    [(pk, chat)] = chats.items()
    delivery.chat_id, delivery.chat_name = str(pk), _name(chat)[:200]


def active() -> BackupDelivery | None:
    return BackupDelivery.objects.filter(enabled=True).exclude(token_encrypted="").first()


@sensitive_variables()
def send_test(delivery: BackupDelivery) -> None:
    if not delivery.chat_id:
        find_chat(delivery)
        delivery.save()
    token = crypto.decrypt(delivery.token_encrypted)
    text = "Mavio: the nightly backup will be sent to this chat."
    _call(token, "sendMessage", {"chat_id": delivery.chat_id, "text": text})


def _parts(stream, size):
    """(bytes, number) with exactly `size` bytes in all."""
    left = size
    for number in range(1, ceil(size / PART) + 1):
        content = stream.read(min(PART, left))
        if len(content) != min(PART, left):
            raise DeliveryError("The backup ended early.")
        left -= len(content)
        yield number, content


@sensitive_variables()
def _send(delivery, name, stream, size) -> int:
    count = ceil(size / PART)
    if not 0 < count <= MAX_PARTS:
        raise DeliveryError(f"A backup of {size} bytes cannot be sent through Telegram.")
    if not delivery.chat_id:
        find_chat(delivery)
    token = crypto.decrypt(delivery.token_encrypted)
    for number, content in _parts(stream, size):
        filename = name if count == 1 else f"{name}.{number:02}of{count:02}"
        caption = f"{name}\n{number}/{count}, {size} bytes in all"
        fields = {"chat_id": delivery.chat_id, "caption": caption, "disable_notification": "true"}
        _call(token, "sendDocument", fields, document=(content, filename))
        if number < count:
            time.sleep(1)  # one message a second to a chat
    return count


def deliver(name: str, stream, size: int) -> int:
    """Send the file; returns the number of parts, 0 if no delivery is set up. How it went is
    kept for the admin and for `manage.py monitor`."""
    delivery = active()
    if delivery is None:
        return 0
    failure = ""
    try:
        count = _send(delivery, name, stream, size)
    except DeliveryError as error:
        failure = str(error)
    except crypto.DecryptionError:
        failure = "The stored token cannot be read: enter it again."
    fields = {"last_error": failure[:300]}
    if not failure:
        fields |= {
            "last_sent_at": timezone.now(),
            "last_file": name,
            "chat_id": delivery.chat_id,
            "chat_name": delivery.chat_name,
        }
    BackupDelivery.objects.filter(pk=delivery.pk).update(**fields)
    if failure:
        raise DeliveryError(failure)
    return count
