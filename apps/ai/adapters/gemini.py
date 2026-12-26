"""Google Gemini, through the Interactions API with `store=False`: nothing is kept on their side,
so the whole history is sent each time and thought signatures are replayed as they are."""

from dataclasses import replace

import httpx2
from django.views.decorators.debug import sensitive_variables
from google import genai
from google.genai import types
from google.genai._gaos.lib.compat_errors import APIConnectionError, APIError, APITimeoutError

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

_BLOCKED = frozenset(
    {
        "blocklist",
        "content_blocked",
        "image_other",
        "image_prohibited_content",
        "image_recitation",
        "image_safety",
        "jailbreak",
        "language",
        "prohibited_content",
        "recitation",
        "safety",
        "spii",
    }
)
_EVENT_ERRORS = {
    "api_error": ProviderUnavailable,
    "service_unavailable": ProviderUnavailable,
    "deadline_exceeded": ProviderUnavailable,
    "rate_limit_exceeded": RateLimited,
    "quota_exceeded": RateLimited,
    "too_many_requests": RateLimited,
    "authentication": InvalidCredential,
    "payment_required": InvalidCredential,  # prepaid credit used up (402)
    "permission_denied": InvalidCredential,
    "model_not_found": ModelNotFound,
    "not_found": ModelNotFound,
}
_THINKING_LEVELS = {"xhigh": "high", "max": "high"}


def _text(text: str) -> list:
    return [{"type": "text", "text": text}]


def _steps(items):
    for item in items:
        if isinstance(item, UserMessage):
            yield {"type": "user_input", "content": _text(item.text)}
        elif isinstance(item, AssistantMessage):
            yield {"type": "model_output", "content": _text(item.text)}
        elif isinstance(item, ModelTurn):
            yield from item.data
        elif isinstance(item, ToolResults):
            for result in item.results:
                yield {
                    "type": "function_result",
                    "call_id": result.call_id,
                    "name": result.name,
                    "result": _text(result.content),
                    "is_error": result.is_error,
                }


def _error_code(error) -> str:
    body = getattr(error, "body", None)
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        return str(body["error"].get("code") or "")
    return ""


def _sdk_error(error: Exception, *, started: bool) -> AIError:
    if isinstance(error, APIConnectionError):
        sent = started or not transport.never_sent(error)
        return base.connection_error(timed_out=isinstance(error, APITimeoutError), sent=sent)
    status = getattr(error, "status_code", None)
    if status is None or status < 300:
        return ProviderUnavailable("invalid_response")
    code = _error_code(error)
    if code in _BLOCKED:
        return Refused(code)
    return base.http_error(status, getattr(error, "response", None))


def _event_error(code: str, attempts: list) -> AIError:
    if code in _BLOCKED:
        return Refused(code, attempts=attempts)
    if code in _EVENT_ERRORS:
        return _EVENT_ERRORS[code](code, attempts=attempts)
    return BadRequest("interaction_failed", attempts=attempts)


def _usage(value) -> Usage | None:
    if value is None or value.total_input_tokens is None:
        return None
    cached = value.total_cached_tokens or 0
    return Usage(
        input=max(value.total_input_tokens - cached, 0),
        cache_read=cached,
        # Thoughts are reported apart and billed as output.
        output=(value.total_output_tokens or 0) + (value.total_thought_tokens or 0),
    )


def _image_usage(value, images: int, at_most: int) -> Usage | None:
    usage = _usage(value)
    if usage is None:
        return None
    total = value.total_output_tokens or 0
    drawn = sum(
        item.tokens or 0
        for item in value.output_tokens_by_modality or []
        if item.modality == "image"
    )
    if images and not drawn:
        # No breakdown: all of the output is taken for the image, the dearer of the two, and
        # the most an image can be if there is no output at all. Never under.
        drawn = total or at_most
    thoughts = value.total_thought_tokens or 0
    return replace(usage, output=max(total - drawn, 0) + thoughts, image=drawn, images=images)


def _check_status(status: str, attempts: list) -> None:
    if status in ("incomplete", "requires_continuation", "budget_exceeded"):
        raise OutputTruncated("max_output_tokens", attempts=attempts)
    if status not in ("completed", "requires_action"):
        raise InvalidOutput("unexpected_status", attempts=attempts)


class GeminiAdapter:
    def __init__(self, *, api_key: str, base_url: str):
        self._api_key = api_key
        self._base_url = base_url

    @sensitive_variables()
    def _client(self):
        # Everything that the SDK would otherwise take from the environment is given here.
        return genai.Client(
            vertexai=False,
            api_key=self._api_key,
            http_options=types.HttpOptions(
                base_url=self._base_url,
                api_version="v1",
                timeout=int(transport.READ_TIMEOUT * 1000),
                retry_options=types.HttpRetryOptions(attempts=transport.MAX_RETRIES + 1),
                httpx_client=transport.http_client(),
            ),
        )

    def _params(self, request: base.Request) -> dict:
        config = {"max_output_tokens": request.max_output_tokens}
        if request.effort:
            config["thinking_level"] = _THINKING_LEVELS.get(request.effort, request.effort)
        params = {
            "model": request.model,
            "input": list(_steps(request.items)),
            "store": False,
            "generation_config": config,
            # One request per call, so that each one is reserved and billed by itself.
            "automatic_continuation": False,
        }
        if request.system:
            params["system_instruction"] = request.system
        if request.schema is not None:
            params["response_format"] = {
                "type": "text",
                "mime_type": "application/json",
                "schema": request.schema,
            }
        if request.tools:
            params["tools"] = [
                {
                    "type": "function",
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": schema,
                }
                for tool, schema in zip(request.tools, request.tool_schemas, strict=True)
            ]
        return params

    def image(self, request: base.ImageRequest) -> base.Pictures:
        try:
            client = self._client()
            try:
                interaction = client.interactions.create(
                    model=request.model,
                    input=[{"type": "user_input", "content": _text(request.prompt)}],
                    store=False,
                    response_format={
                        "type": "image",
                        "aspect_ratio": request.aspect_ratio,
                        "image_size": request.size,
                        "mime_type": "image/jpeg",
                    },
                    generation_config={"max_output_tokens": request.max_output_tokens},
                    automatic_continuation=False,
                )
            finally:
                client.close()
            values = [
                part.data
                for step in interaction.steps or []
                if step.type == "model_output"
                for part in step.content or []
                if part.type == "image" and part.data
            ]
            usage = _image_usage(interaction.usage, len(values), request.image_tokens)
            attempts = base.one_attempt(request.model, usage)
            if interaction.status == "failed":
                errors = interaction.errors or []
                raise _event_error(errors[0].code if errors else "", attempts)
            _check_status(interaction.status, attempts)
            return base.Pictures(base.decoded(values, attempts), attempts)
        except (APIError, APIConnectionError) as error:
            failed = _sdk_error(error, started=False)
            if isinstance(failed, Refused) and not failed.attempts:
                failed.billed = False
            raise failed from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ProviderUnavailable("invalid_response") from None

    def complete(self, request: base.Request) -> base.Completion:
        try:
            client = self._client()
            try:
                interaction = client.interactions.create(**self._params(request))
            finally:
                client.close()
            attempts = base.one_attempt(request.model, _usage(interaction.usage))
            if interaction.status == "failed":
                errors = interaction.errors or []
                raise _event_error(errors[0].code if errors else "", attempts)
            _check_status(interaction.status, attempts)
            steps = interaction.steps or []
            return base.Completion(
                text="".join(
                    part.text
                    for step in steps
                    if step.type == "model_output"
                    for part in step.content or []
                    if part.type == "text"
                ),
                tool_calls=[
                    (step.name, step.id, base.arguments(step.arguments))
                    for step in steps
                    if step.type == "function_call"
                ],
                state=[
                    step.model_dump(mode="json", by_alias=True, exclude_unset=True)
                    for step in steps
                ],
                attempts=attempts,
            )
        except (APIError, APIConnectionError) as error:
            raise _sdk_error(error, started=False) from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ProviderUnavailable("invalid_response") from None

    def stream(self, request: base.Request):
        started = False
        final = None
        text = []
        try:
            client = self._client()
            try:
                events = client.interactions.create(**self._params(request), stream=True)
                with events:
                    for event in events:
                        started = True
                        kind = event.event_type
                        if kind == "step.delta" and event.delta.type == "text":
                            text.append(event.delta.text)
                            yield event.delta.text
                        elif kind == "interaction.completed":
                            final = event.interaction
                        elif kind == "error":
                            code = (event.error and event.error.code) or ""
                            raise _event_error(code, [])
            finally:
                client.close()
            if final is None:
                raise ProviderUnavailable("stream_cut")
            attempts = base.one_attempt(request.model, _usage(final.usage))
            _check_status(final.status, attempts)
            return base.Completion(text="".join(text), attempts=attempts)
        except (APIError, APIConnectionError) as error:
            raise _sdk_error(error, started=started) from None
        except httpx2.TransportError as error:
            timed_out = isinstance(error, httpx2.TimeoutException)
            raise base.connection_error(timed_out=timed_out, sent=True) from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ProviderUnavailable("invalid_response") from None
