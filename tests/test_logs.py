import json
import logging

import pytest

from apps.core.logs import REDACTED, redact

# Made-up values, assembled so that secret scanners do not mistake the source for a leak.
TELEGRAM = ":".join(["7123456789", "AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"])
OPENAI = "-".join(["sk", "proj", "Ab12Cd34Ef56Gh78"])
ANTHROPIC = "-".join(["sk", "ant", "api03", "Ab12Cd34_Ef56", "Gh78"])
GOOGLE = "".join(["AIza", "SyA1234567890abcdefghijklmnopqrstu"])
BEARER = "eyJhbGciOi.eyJzdWIi.c2lnbmF0dXJl"
SECRETS = [TELEGRAM, OPENAI, ANTHROPIC, GOOGLE, BEARER]

logger = logging.getLogger("apps.test")


@pytest.mark.parametrize(
    "text",
    [
        f"token {TELEGRAM} rejected",
        f"POST https://api.telegram.org/bot{TELEGRAM}/sendMessage",
        f"key={OPENAI}",
        f"x-api-key: {ANTHROPIC}",
        f"?key={GOOGLE}",
        f"Authorization: Bearer {BEARER}",
        f"authorization: bearer {BEARER}",
    ],
)
def test_redact(text):
    result = redact(text)
    assert REDACTED in result
    assert not any(secret in result for secret in SECRETS)


def test_ordinary_text_is_untouched():
    text = "task-management at 12:30, request 5f1c9a"
    assert redact(text) == text


@pytest.mark.parametrize("secret", SECRETS)
def test_message_args_and_exception_are_redacted(log_output, secret):
    value = f"Bearer {secret}"
    logger.warning("message %s", value)
    logger.warning(f"inline {value}")
    logger.warning("mapping %(key)s", {"key": value})
    logger.warning({"payload": value})
    try:
        raise ValueError(f"upstream said {value}")
    except ValueError:
        logger.exception("call failed for %s", value)
    logger.warning("with stack %s", value, stack_info=True)

    assert secret not in log_output.raw()
    entries = log_output()
    assert len(entries) == 6
    assert "ValueError" in entries[4]["exception"]
    assert REDACTED in entries[4]["exception"]


def test_a_broken_format_string_does_not_leak(log_output):
    logger.warning("%d", OPENAI)
    assert OPENAI not in log_output.raw()
    assert REDACTED in log_output()[0]["message"]


def test_entry_is_structured(log_output):
    logger.info("hello %s", "world")
    entry = log_output()[0]
    assert entry["message"] == "hello world"
    assert entry["level"] == "INFO"
    assert entry["logger"] == "apps.test"
    assert entry["request_id"] is None
    assert entry["time"].endswith("+00:00")
    json.dumps(entry)


@pytest.mark.parametrize("name", ["django", "django.server", "uvicorn.access", "uvicorn.error"])
def test_third_party_loggers_have_no_own_handlers(name):
    assert logging.getLogger(name).handlers == []
    assert logging.getLogger(name).propagate
