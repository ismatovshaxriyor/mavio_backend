"""OpenAI, through the Responses API. Nothing is stored on their side (`store=False`); reasoning
items come back encrypted and are replayed as they are."""

import httpx2
import openai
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

# Safety blocks that arrive as an error instead of a refusal.
_BLOCKED = frozenset(
    {
        "bio_policy",
        "content_policy_violation",
        "cyber_policy",
        "moderation_blocked",
        "image_content_policy_violation",
        "invalid_prompt",
        "misalignment_policy_violation",
    }
)
# No credit or no spend limit left. It comes as a 429, and waiting does not help.
_EXHAUSTED = frozenset(
    {
        "api_key_spend_limit_exceeded",
        "credit_balance_exhausted",
        "organization_spend_limit_exceeded",
        "organization_usage_limit_exceeded",
        "project_spend_limit_exceeded",
    }
)


def _exhausted(code, kind) -> str | None:
    if code in _EXHAUSTED:
        return code
    # The broader type of every billing error, also when the code is a new one.
    return "insufficient_quota" if "insufficient_quota" in (code, kind) else None


@sensitive_variables()
def build_client(api_key: str, base_url: str):
    """Explicit key and URL; nothing else of the environment reaches a request."""
    client = openai.OpenAI(
        api_key=api_key,
        base_url=base_url,
        timeout=transport.timeout(),
        max_retries=transport.MAX_RETRIES,
        http_client=transport.http_client(),
    )
    client.organization = None
    client.project = None
    client.admin_api_key = None
    client._custom_headers = {}
    return client


def sdk_error(error: Exception, *, started: bool = False) -> AIError:
    """Ours for an `openai` exception."""
    if isinstance(error, openai.APIConnectionError):
        timed_out = isinstance(error, openai.APITimeoutError)
        sent = started or not transport.never_sent(error)
        return base.connection_error(timed_out=timed_out, sent=sent)
    if isinstance(error, openai.APIStatusError):
        if error.code in _BLOCKED:
            return Refused(error.code)
        if code := _exhausted(error.code, error.type):
            return InvalidCredential(code, billed=False)
        if error.code == "model_not_found":
            return ModelNotFound(error.code, billed=False)
        return base.http_error(error.status_code, error.response)
    # An error event inside a stream, or a body the SDK cannot read.
    return ProviderUnavailable("stream_error" if started else "invalid_response")


def transport_error(error: Exception) -> AIError:
    """A connection that breaks while the answer is read: the SDK does not wrap these."""
    timed_out = isinstance(error, httpx2.TimeoutException)
    return base.connection_error(timed_out=timed_out, sent=True)


def _failed(code: str | None, attempts: list) -> AIError:
    if code in _BLOCKED:
        return Refused(code, attempts=attempts)
    if exhausted := _exhausted(code, None):
        return InvalidCredential(exhausted, attempts=attempts)
    if code == "model_not_found":
        return ModelNotFound(code, attempts=attempts)
    if code == "rate_limit_exceeded":
        return RateLimited(code, attempts=attempts)
    if code in ("server_error", None):
        return ProviderUnavailable("server_error", attempts=attempts)
    return BadRequest("response_failed", attempts=attempts)


def _usage(value) -> Usage | None:
    if value is None:
        return None
    details = value.input_tokens_details
    cached = (details and details.cached_tokens) or 0
    written = (details and details.cache_write_tokens) or 0
    return Usage(
        input=max(value.input_tokens - cached - written, 0),
        cache_read=cached,
        cache_write=written,
        output=value.output_tokens,
    )


def _input(items):
    for item in items:
        if isinstance(item, UserMessage):
            yield {"role": "user", "content": item.text}
        elif isinstance(item, AssistantMessage):
            yield {"role": "assistant", "content": item.text}
        elif isinstance(item, ModelTurn):
            yield from item.data
        elif isinstance(item, ToolResults):
            for result in item.results:
                yield {
                    "type": "function_call_output",
                    "call_id": result.call_id,
                    "output": result.content,
                }


# Aspect ratio to the sizes of the Images API.
_SIZES = {"1:1": "1024x1024", "3:2": "1536x1024", "2:3": "1024x1536"}


def _image_usage(value, images: int) -> Usage | None:
    if value is None:
        return None
    details = value.output_tokens_details
    # Without a breakdown all of the output is taken for the image, the dearer of the two.
    drawn = details.image_tokens if details else value.output_tokens
    written = details.text_tokens if details else 0
    return Usage(input=value.input_tokens, output=written, image=drawn, images=images)


class OpenAIAdapter:
    def __init__(self, *, api_key: str, base_url: str):
        self._api_key = api_key
        self._base_url = base_url

    def _params(self, request: base.Request) -> dict:
        params = {
            "model": request.model,
            "input": list(_input(request.items)),
            "max_output_tokens": request.max_output_tokens,
            "store": False,
            "include": ["reasoning.encrypted_content"],
        }
        if request.system:
            params["instructions"] = request.system
        if request.effort:
            params["reasoning"] = {"effort": request.effort}
        if request.schema is not None:
            params["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": "answer",
                    "schema": request.schema,
                    "strict": True,
                }
            }
        if request.tools:
            params["tools"] = [
                {
                    "type": "function",
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": schema,
                    "strict": True,
                }
                for tool, schema in zip(request.tools, request.tool_schemas, strict=True)
            ]
        return params

    def _completion(self, request, response) -> base.Completion:
        attempts = base.one_attempt(request.model, _usage(response.usage))
        if response.status == "failed":
            raise _failed(response.error and response.error.code, attempts)
        refused = any(
            part.type == "refusal"
            for item in response.output
            if item.type == "message"
            for part in item.content
        )
        if refused:
            raise Refused("refusal", attempts=attempts)
        if response.status == "incomplete":
            reason = response.incomplete_details and response.incomplete_details.reason
            if reason == "content_filter":
                raise Refused(reason, attempts=attempts)
            raise OutputTruncated("max_output_tokens", attempts=attempts)
        if response.status != "completed":
            raise InvalidOutput("unexpected_status", attempts=attempts)
        return base.Completion(
            text=response.output_text,
            tool_calls=[
                (item.name, item.call_id, base.arguments(item.arguments))
                for item in response.output
                if item.type == "function_call"
            ],
            state=[item.to_dict(mode="json") for item in response.output],
            attempts=attempts,
        )

    def image(self, request: base.ImageRequest) -> base.Pictures:
        """One image from the Images API. Nothing about it is kept by us on their side."""
        try:
            with build_client(self._api_key, self._base_url) as client:
                response = client.images.generate(
                    model=request.model,
                    prompt=request.prompt,
                    n=1,
                    size=_SIZES[request.aspect_ratio],
                    quality=request.quality,
                    output_format="jpeg",
                )
            values = [item.b64_json for item in response.data or [] if item.b64_json]
            attempts = base.one_attempt(request.model, _image_usage(response.usage, len(values)))
            return base.Pictures(base.decoded(values, attempts), attempts)
        except openai.OpenAIError as error:
            failed = sdk_error(error)
            if isinstance(failed, Refused) and not failed.attempts:
                failed.billed = False  # the request was turned away
            raise failed from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ProviderUnavailable("invalid_response") from None

    def complete(self, request: base.Request) -> base.Completion:
        try:
            with build_client(self._api_key, self._base_url) as client:
                response = client.responses.create(**self._params(request))
            return self._completion(request, response)
        except openai.OpenAIError as error:
            raise sdk_error(error) from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ProviderUnavailable("invalid_response") from None

    def stream(self, request: base.Request):
        started = False
        final = None
        try:
            with build_client(self._api_key, self._base_url) as client:
                with client.responses.create(**self._params(request), stream=True) as events:
                    for event in events:
                        started = True
                        if event.type == "response.output_text.delta":
                            yield event.delta
                        elif event.type in (
                            "response.completed",
                            "response.incomplete",
                            "response.failed",
                        ):
                            final = event.response
                        elif event.type == "error":
                            raise _failed(event.code, [])
            if final is None:
                raise ProviderUnavailable("stream_cut")
            return self._completion(request, final)
        except openai.OpenAIError as error:
            raise sdk_error(error, started=started) from None
        except httpx2.TransportError as error:
            raise transport_error(error) from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ProviderUnavailable("invalid_response") from None
