"""The Telegram Bot API (https://core.telegram.org/bots/api), the few methods Mavio uses.

The token is part of the URL path, so no URL, request or library exception leaves this module:
a failure is a `TelegramError` with a kind of our own, raised outside any `except` block so
that it carries no traceback of the library's. The HTTP client's loggers are silenced in
settings.

The kind says whether the message may be sent again, which matters only for sending:

- `refused`: Telegram answered 400, 401 or 403. Nothing was published.
- `rate_limited`: 429. Nothing was published; wait `retry_after`.
- `not_sent`: no connection was made, or sending is switched off. Nothing left us.
- `unknown`: anything else, once the request may have left. It may have been published.
"""

import json
import secrets
from urllib.parse import urlsplit

import httpcore
from django.conf import settings
from django.views.decorators.debug import sensitive_variables

from apps.core.logs import redact

REAL_HOST = "api.telegram.org"
TIMEOUT = {"connect": 5.0, "read": 20.0, "write": 20.0, "pool": 5.0}
MAX_ANSWER = 1_000_000


class TelegramError(Exception):
    def __init__(self, kind, *, status=None, retry_after=None, detail=""):
        super().__init__(f"Telegram request failed: {kind} {status or ''}".strip())
        self.kind, self.status, self.retry_after = kind, status, retry_after
        self.detail = detail  # Telegram's own words about a refusal


def sending_allowed() -> bool:
    """Without `TELEGRAM_SENDING` nothing is ever sent to the real Telegram."""
    return settings.TELEGRAM_SENDING or urlsplit(settings.TELEGRAM_API_URL).hostname != REAL_HOST


def _multipart(fields, name, content, content_type, filename=""):
    boundary = secrets.token_hex(16)
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
        for key, value in fields.items()
    ]
    filename = filename or f"image.{content_type.rsplit('/', 1)[-1]}"
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
        f'filename="{filename}"\r\nContent-Type: {content_type}\r\n\r\n'.encode()
    )
    parts += [content, f"\r\n--{boundary}--\r\n".encode()]
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


@sensitive_variables()
def _request(url, body, content_type, timeout=TIMEOUT) -> tuple[int, bytes]:
    headers = [
        (b"Host", urlsplit(url).netloc.encode()),
        (b"Content-Type", content_type.encode()),
        (b"Content-Length", str(len(body)).encode()),
    ]
    # A new pool each time: a failure to connect then always means that nothing was sent.
    # It reads no proxy settings from the environment.
    with (
        httpcore.ConnectionPool() as pool,
        pool.stream(
            "POST", url, headers=headers, content=body, extensions={"timeout": timeout}
        ) as response,
    ):
        answer = bytearray()
        for chunk in response.iter_stream():
            answer += chunk
            if len(answer) > MAX_ANSWER:
                raise ValueError
        return response.status, bytes(answer)


@sensitive_variables()
def call(
    token: str, method: str, fields: dict | None = None, photo=None, *, document=None, own=False
) -> dict:
    """`photo` is (bytes, content type), `document` (bytes, file name). `own` is for messages to
    the operators, which TELEGRAM_SENDING, the switch for customers' posts, does not hold back.
    Returns the `result` of a successful answer: an object, or a list for getUpdates."""
    if method.startswith("send") and not own and not sending_allowed():
        raise TelegramError("not_sent", detail="sending_disabled")
    fields = fields or {}
    timeout, expected = TIMEOUT, list if method == "getUpdates" else dict
    if document is not None:
        content, filename = document
        body, content_type = _multipart(
            fields, "document", content, "application/octet-stream", filename
        )
        timeout = {**TIMEOUT, "read": 120.0, "write": 60.0}
    elif photo is None:
        body, content_type = json.dumps(fields).encode(), "application/json"
    else:
        body, content_type = _multipart(fields, "photo", *photo)
    url = f"{settings.TELEGRAM_API_URL}/bot{token}/{method}"
    failure = None
    try:
        status, raw = _request(url, body, content_type, timeout)
    except (httpcore.ConnectError, httpcore.ConnectTimeout):
        failure = "not_sent"
    except Exception:  # whatever it was, the request may have left
        failure = "unknown"
    if failure:
        raise TelegramError(failure)
    try:
        answer = json.loads(raw)
        ok = answer["ok"]
    except (ValueError, KeyError, TypeError):
        answer, ok = {}, None
    if status == 200 and ok is True and isinstance(answer.get("result"), expected):
        return answer["result"]
    if ok is not False or status not in (400, 401, 403, 429):
        raise TelegramError("unknown", status=status)
    detail = redact(str(answer.get("description", "")))[:200]
    if status == 429:
        parameters = answer.get("parameters")
        wait = parameters.get("retry_after") if isinstance(parameters, dict) else None
        wait = wait if isinstance(wait, int) and wait > 0 else None
        raise TelegramError("rate_limited", status=status, retry_after=wait, detail=detail)
    raise TelegramError("refused", status=status, detail=detail)
