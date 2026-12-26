"""Claude, through the Messages API.

Thinking is always adaptive and left unset, depth is set by `output_config.effort`, and no
sampling parameter, prefill or forced tool choice is ever sent. Every request is streamed, so a
long answer cannot run into an idle timeout.
"""

import anthropic
import httpx2
from django.views.decorators.debug import sensitive_variables

from apps.ai import transport
from apps.ai.adapters import base
from apps.ai.errors import (
    AIError,
    BadRequest,
    InvalidCredential,
    InvalidOutput,
    ModelNotFound,
    OutputTruncated,
    ProviderUnavailable,
    RateLimited,
    Refused,
)
from apps.ai.types import AssistantMessage, ModelTurn, ToolResults, Usage, UserMessage

FALLBACK_BETA = "server-side-fallback-2026-07-01"
# A refusal before any output is billed in these categories only.
BILLED_REFUSALS = frozenset({"bio", "frontier_llm", "reasoning_extraction"})
_STREAM_ERRORS = {
    "overloaded_error": ProviderUnavailable,
    "api_error": ProviderUnavailable,
    "timeout_error": ProviderUnavailable,
    "rate_limit_error": RateLimited,
    "authentication_error": InvalidCredential,
    "permission_error": InvalidCredential,
    "billing_error": InvalidCredential,
    "not_found_error": ModelNotFound,
}
# A used-up spend cap arrives as a 429 with one of these in `error.details.error_code`.
_SPEND_CAPS = frozenset({"enforced_spend_limit_reached", "contract_spend_limit_reached"})
# A spend limit the account set itself is a plain 400; only the start of the message tells.
_OWN_SPEND_LIMIT = "You have reached your specified "


def _messages(items):
    for item in items:
        if isinstance(item, UserMessage):
            yield {"role": "user", "content": item.text}
        elif isinstance(item, AssistantMessage):
            yield {"role": "assistant", "content": item.text}
        elif isinstance(item, ModelTurn):
            yield {"role": "assistant", "content": item.data}
        elif isinstance(item, ToolResults):
            yield {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": result.call_id,
                        "content": result.content,
                        "is_error": result.is_error,
                    }
                    for result in item.results
                ],
            }


def _block(block) -> dict:
    """A response block in the form the API takes back, unchanged."""
    if block.type == "thinking":
        return {"type": "thinking", "thinking": block.thinking, "signature": block.signature}
    if block.type == "text":
        return {"type": "text", "text": block.text}
    if block.type == "tool_use":
        return {"type": "tool_use", "id": block.id, "name": block.name, "input": block.input}
    return block.to_dict(mode="json")


def _replayable(content) -> list:
    """After a mid-answer fallback the declined model's reasoning and tool calls are left out."""
    boundary = max((i for i, block in enumerate(content) if block.type == "fallback"), default=0)
    return [
        _block(block)
        for index, block in enumerate(content)
        if index >= boundary or block.type not in ("thinking", "redacted_thinking", "tool_use")
    ]


def _usage(value) -> Usage:
    return Usage(
        input=value.input_tokens or 0,
        cache_read=value.cache_read_input_tokens or 0,
        cache_write=value.cache_creation_input_tokens or 0,
        output=value.output_tokens or 0,
    )


def _spending_stopped(error) -> str | None:
    """A safe code when the account may not spend any more."""
    body = error.body if isinstance(error.body, dict) else {}
    detail = body.get("error")
    detail = detail if isinstance(detail, dict) else {}
    codes = detail.get("details")
    code = codes.get("error_code") if isinstance(codes, dict) else None
    if code in _SPEND_CAPS:
        return code
    if detail.get("type") == "invalid_request_error":
        if str(detail.get("message", "")).startswith(_OWN_SPEND_LIMIT):
            return "spend_limit_reached"
    return None


def _category(details) -> str | None:
    return getattr(details, "category", None)


def _attempts(message, request) -> list:
    """Every billed attempt, each under the model that ran it: the one asked, or its fallback."""

    def name(model):
        fallback = request.refusal_fallback
        return fallback if fallback and model == fallback else request.model

    declined = {
        block.from_.model: block.trigger.category
        for block in message.content
        if block.type == "fallback"
    }
    final = _category(message.stop_details) if message.stop_reason == "refusal" else None
    iterations = [
        item
        for item in message.usage.iterations or []
        if item.type in ("message", "fallback_message")
    ]
    if not iterations:
        usage = _usage(message.usage)
        unbilled = (
            message.stop_reason == "refusal" and not usage.output and final not in BILLED_REFUSALS
        )
        return [] if unbilled else [(name(message.model), usage)]
    attempts = []
    for index, item in enumerate(iterations):
        model = item.model or request.model
        usage = _usage(item)
        last = index == len(iterations) - 1
        refused = not last or message.stop_reason == "refusal"
        category = final if last else declined.get(model)
        if refused and not usage.output and category not in BILLED_REFUSALS:
            continue
        attempts.append((name(model), usage))
    return attempts


class AnthropicAdapter:
    def __init__(self, *, api_key: str, base_url: str):
        self._api_key = api_key
        self._base_url = base_url

    @sensitive_variables()
    def _client(self):
        # Both are explicit: the SDK must never pick up a key, token or profile of this machine.
        client = anthropic.Anthropic(
            api_key=self._api_key,
            base_url=self._base_url,
            timeout=transport.timeout(),
            max_retries=transport.MAX_RETRIES,
            http_client=transport.http_client(),
        )
        # ANTHROPIC_CUSTOM_HEADERS is read even then.
        client._custom_headers = {}
        return client

    def _params(self, request: base.Request) -> dict:
        params = {
            "model": request.model,
            "max_tokens": request.max_output_tokens,
            "messages": list(_messages(request.items)),
        }
        if request.system:
            # The cache breakpoint covers the tools too: they come before the system text.
            params["system"] = [
                {"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}
            ]
        output = {}
        if request.effort:
            output["effort"] = request.effort
        if request.schema is not None:
            output["format"] = {"type": "json_schema", "schema": request.schema}
        if output:
            params["output_config"] = output
        if request.tools:
            params["tools"] = [
                {"name": tool.name, "description": tool.description, "input_schema": schema}
                for tool, schema in zip(request.tools, request.tool_schemas, strict=True)
            ]
        if request.refusal_fallback:
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = [{"model": request.refusal_fallback}]
        return params

    def _events(self, request: base.Request):
        """Yields text deltas and returns the final message."""
        seen = None
        characters = 0

        def cut_off(error: AIError) -> AIError:
            """What is known of an answer that broke off."""
            if seen:
                error.attempts, error.interrupted, error.billed = seen, True, None
                error.seen_characters = characters
            return error

        try:
            with self._client() as client:
                with client.beta.messages.stream(**self._params(request)) as stream:
                    for event in stream:
                        if event.type == "message_start":
                            seen = [(event.message.model, _usage(event.message.usage))]
                        elif event.type == "text":
                            characters += len(event.text)
                            yield event.text
                    message = stream.get_final_message()
        except anthropic.APITimeoutError as error:
            sent = not transport.never_sent(error)
            raise cut_off(base.connection_error(timed_out=True, sent=sent)) from None
        except anthropic.APIConnectionError as error:
            sent = not transport.never_sent(error)
            raise cut_off(base.connection_error(timed_out=False, sent=sent)) from None
        except httpx2.TransportError as error:
            # The SDK wraps these only until the answer starts.
            timed_out = isinstance(error, httpx2.TimeoutException)
            raise cut_off(base.connection_error(timed_out=timed_out, sent=True)) from None
        except anthropic.APIStatusError as error:
            raise cut_off(self._status_error(error)) from None
        except anthropic.APIError:
            raise cut_off(ProviderUnavailable("invalid_response")) from None
        except (
            AssertionError,  # the SDK asserts that a stream held a message
            AttributeError,
            IndexError,
            KeyError,
            RuntimeError,
            TypeError,
            ValueError,
        ):
            # A response that is not the Messages API, or tool input that is not JSON.
            raise cut_off(ProviderUnavailable("invalid_response")) from None
        if message.stop_reason is None:
            raise cut_off(ProviderUnavailable("stream_cut"))
        return message

    @staticmethod
    def _status_error(error) -> AIError:
        if code := _spending_stopped(error):
            return InvalidCredential(code, billed=False)
        if error.status_code != 200:
            return base.http_error(error.status_code, error.response)
        # An error event inside the stream.
        kind = error.type if error.type in _STREAM_ERRORS else "stream_error"
        cls = _STREAM_ERRORS.get(kind, BadRequest)
        # Before `message_start` nothing was generated.
        return cls(kind, billed=False)

    def _completion(self, request, message) -> base.Completion:
        attempts = _attempts(message, request)
        reason = message.stop_reason
        if reason == "refusal":
            category = _category(message.stop_details)
            raise Refused(category or "refusal", attempts=attempts, billed=bool(attempts))
        if reason == "schema_enforcement_failed":
            raise InvalidOutput("schema_enforcement_failed", attempts=attempts)
        if reason in ("max_tokens", "model_context_window_exceeded"):
            raise OutputTruncated(reason, attempts=attempts)
        if reason not in ("end_turn", "stop_sequence", "tool_use"):
            raise InvalidOutput("unexpected_stop_reason", attempts=attempts)
        content = message.content
        return base.Completion(
            text="".join(block.text for block in content if block.type == "text"),
            tool_calls=[
                (block.name, block.id, base.arguments(block.input))
                for block in content
                if block.type == "tool_use" and reason == "tool_use"
            ],
            state=_replayable(content),
            attempts=attempts,
        )

    def image(self, request: base.ImageRequest) -> base.Pictures:
        return base.no_images(request)

    def complete(self, request: base.Request) -> base.Completion:
        events = self._events(request)
        while True:
            try:
                next(events)
            except StopIteration as stop:
                message = stop.value
                break
        # Outside the handler: an error raised inside it would carry the whole message along.
        return self._completion(request, message)

    def stream(self, request: base.Request):
        message = yield from self._events(request)
        return self._completion(request, message)
