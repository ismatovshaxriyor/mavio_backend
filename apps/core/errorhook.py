"""Optional: errors are also posted to an address of the operator's own (ERROR_WEBHOOK_URL).

Only the level, the logger, the redacted message and the kind of exception leave the server:
no traceback, no request, no data. The same message is sent at most once in ten minutes.
"""

import json
import logging
import threading
import time
import urllib.request

from apps.core.logs import redact

REPEAT_SECONDS = 600
TIMEOUT = 5


class WebhookHandler(logging.Handler):
    def __init__(self, url: str):
        super().__init__(level=logging.ERROR)
        self.url = url
        self._sent: dict[tuple, float] = {}

    def emit(self, record):
        try:
            key = (record.name, record.msg)
            now = time.monotonic()
            if now - self._sent.get(key, -REPEAT_SECONDS) < REPEAT_SECONDS:
                return
            if len(self._sent) > 500:
                self._sent.clear()
            self._sent[key] = now
            kind = record.exc_info[0].__name__ if record.exc_info else None
            if kind is None and record.exc_text:
                kind = record.exc_text.strip().splitlines()[-1].split(":")[0]
            body = {
                "level": record.levelname,
                "logger": record.name,
                "message": redact(record.getMessage())[:500],
                "exception": kind,
            }
            threading.Thread(target=self._post, args=(body,), daemon=True).start()
        except Exception:  # reporting must never add an error of its own
            self.handleError(record)

    def _post(self, body):
        request = urllib.request.Request(  # noqa: S310 - https only, checked in settings
            self.url, json.dumps(body).encode(), {"Content-Type": "application/json"}
        )
        try:
            urllib.request.urlopen(request, timeout=TIMEOUT).close()  # noqa: S310
        except Exception:  # noqa: S110 - nowhere left to say it
            pass
