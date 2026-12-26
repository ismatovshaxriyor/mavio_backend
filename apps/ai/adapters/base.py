"""The shape every adapter works in. One method call here is one request to the provider."""

import base64
import binascii
import json
from dataclasses import dataclass, field

from apps.ai.errors import (
    AIError,
    BadRequest,
    InvalidCredential,
    InvalidOutput,
    ModelNotFound,
    ProviderUnavailable,
    RateLimited,
)
from apps.ai.types import AssistantMessage, Item, ModelTurn, Tool, ToolResults, Usage, UserMessage


@dataclass(frozen=True)
class Request:
    model: str
    system: str = field(repr=False)
    items: tuple[Item, ...] = field(repr=False)
    max_output_tokens: int = 0
    effort: str = ""
    schema: dict | None = None
    tools: tuple[Tool, ...] = ()
    tool_schemas: tuple[dict, ...] = ()
    # Whether the provider enforces `schema`; otherwise it is asked for in the prompt.
    native_schema: bool = True
    # Anthropic only: the model the API retries on after a safety refusal.
    refusal_fallback: str = ""


@dataclass(frozen=True)
class ImageRequest:
    model: str
    prompt: str = field(repr=False)
    aspect_ratio: str = "1:1"
    size: str = "1K"
    quality: str = "medium"  # OpenAI only
    max_output_tokens: int = 0
    image_tokens: int = 0  # what one image is billed as at most; 0 if billed by the piece


@dataclass
class Pictures:
    images: list = field(default_factory=list, repr=False)  # bytes
    attempts: list = field(default_factory=list)


def decoded(values, attempts: list) -> list:
    """The bytes of base64 images."""
    try:
        return [base64.b64decode(value, validate=True) for value in values]
    except (binascii.Error, ValueError, TypeError):
        raise InvalidOutput("unreadable_image", attempts=attempts) from None


def no_images(request):
    raise BadRequest("images_not_supported", billed=False)


@dataclass
class Completion:
    text: str = field(default="", repr=False)
    # (name, call id, arguments); arguments are None when they are not a JSON object.
    tool_calls: list = field(default_factory=list, repr=False)
    # What `run_tools` needs to replay this answer.
    state: list = field(default_factory=list, repr=False)
    # (provider model id, usage) of every billed attempt; empty when the provider reported none.
    attempts: list = field(default_factory=list)


def arguments(value) -> dict | None:
    if isinstance(value, str):
        try:
            value = json.loads(value or "{}")
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


def prompt_parts(request: Request):
    """Everything that is sent and counted as input, for the cost estimate."""
    yield request.system
    for item in request.items:
        if isinstance(item, UserMessage | AssistantMessage):
            yield item.text
        elif isinstance(item, ModelTurn):
            yield json.dumps(item.data, ensure_ascii=False, default=str)
        elif isinstance(item, ToolResults):
            for result in item.results:
                yield result.call_id
                yield result.name
                yield result.content
    for tool, schema in zip(request.tools, request.tool_schemas, strict=True):
        yield tool.name
        yield tool.description
        yield json.dumps(schema, ensure_ascii=False)
    if request.schema is not None:
        yield json.dumps(request.schema, ensure_ascii=False)


def retry_after(response) -> int | None:
    value = getattr(response, "headers", {}).get("retry-after", "")
    try:
        return max(0, int(float(value)))
    except (ValueError, OverflowError):
        return None


def http_error(status: int, response=None, *, code: str = "") -> AIError:
    """The error for an HTTP status, the same for every provider."""
    code = code or f"http_{status}"
    if code == "model_not_found":
        return ModelNotFound(code, billed=False)
    if status in (401, 402, 403):
        return InvalidCredential(code, billed=False)
    if status == 404:
        return ModelNotFound(code, billed=False)
    if status == 429:
        return RateLimited(code, retry_after=retry_after(response), billed=False)
    if status in (503, 529):
        return ProviderUnavailable(code, billed=False)
    if status >= 500 or status == 408:
        return ProviderUnavailable(code)
    if 300 <= status < 400:
        return ProviderUnavailable("redirect_refused", billed=False)
    return BadRequest(code, billed=False)


def connection_error(*, timed_out: bool, sent: bool) -> ProviderUnavailable:
    return ProviderUnavailable(
        "timeout" if timed_out else "connection_failed", billed=None if sent else False
    )


def one_attempt(model: str, usage: Usage | None) -> list:
    return [] if usage is None else [(model, usage)]
