"""Prompts, answers, reasoning and keys stay out of logs, errors and every table but none."""

import json
import logging
import traceback

import pytest
from django.apps import apps
from pydantic import BaseModel

from apps.ai import client as ai
from apps.ai.types import Tool, UserMessage
from tests import ai_fake
from tests.helpers import make_user, make_workspace

pytestmark = pytest.mark.django_db

SDK_LOGGERS = [
    "anthropic",
    "openai",
    "google_genai",
    "google.genai",
    "httpx",
    "httpx2",
    "httpcore",
    "httpcore2",
]
PROMPT, SYSTEM = "PROMPT-MARKER", "SYSTEM-MARKER"
MARKERS = [
    PROMPT,
    SYSTEM,
    "ANSWER-MARKER",
    "PROVIDER-MESSAGE",
    "REFUSAL-EXPLANATION",
    ai_fake.KEY,
]


class Answer(BaseModel):
    ok: bool


def everything_stored() -> str:
    rows = []
    for model in apps.get_models():
        rows += list(model.objects.values())
    return json.dumps(rows, default=str)


@pytest.mark.parametrize("adapter", list(ai_fake.WIRES))
def test_no_content_and_no_key_leaks(adapter, monkeypatch, settings, log_output, capfd):
    # What ANTHROPIC_LOG=debug and its like would do.
    for name in SDK_LOGGERS:
        monkeypatch.setattr(logging.getLogger(name), "level", logging.DEBUG)
    wire = ai_fake.WIRES[adapter]
    errors = []
    with ai_fake.serve() as server:
        ai_fake.connect(adapter, server, monkeypatch, settings)
        workspace = make_workspace(make_user())
        call = ai.Call(workspace, "fast-extract", "chat", job="chat")
        messages = [UserMessage(PROMPT)]
        server.queue(
            wire.stream(["ANSWER-", "MARKER"]),
            wire.tool_call("check", {"ok": True}),
            *[wire.text('{"ok": "ANSWER-MARKER"}') for _ in range(4)],
            wire.refusal(),
            wire.error(400, f"PROVIDER-MESSAGE {PROMPT}"),
            wire.error(401, f"PROVIDER-MESSAGE {ai_fake.KEY}"),
        )

        def structured():
            ai.generate_structured(call, Answer, messages, system=SYSTEM)

        results = list(ai.stream_text(call, messages, system=SYSTEM))
        step = ai.run_tools(call, messages, [Tool("check", "x", Answer)])
        for _ in range(4):
            try:
                structured()
            except Exception as error:
                errors.append(error)
    assert len(errors) == 4
    shown = "".join("".join(traceback.format_exception(error)) for error in errors)
    shown += "".join(repr(error) for error in errors) + repr(step) + repr(results[-1])
    out = capfd.readouterr()
    logged = log_output.raw() + out.out + out.err
    for marker in MARKERS:
        assert marker not in logged, marker
        assert marker not in shown, marker
        assert marker not in everything_stored(), marker
    assert wire.state_marker not in logged + shown + everything_stored()
