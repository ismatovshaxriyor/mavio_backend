"""Any service with an OpenAI-style Chat Completions endpoint (DeepSeek, Groq, Mistral,
OpenRouter, vLLM, Ollama and others)."""

import json

import httpx2
import openai

from apps.ai.adapters import base
from apps.ai.adapters.openai import build_client, sdk_error, transport_error
from apps.ai.errors import InvalidOutput, OutputTruncated, ProviderUnavailable, Refused
from apps.ai.types import AssistantMessage, ModelTurn, ToolResults, Usage, UserMessage

JSON_PROMPT = "Reply with one JSON object that matches this JSON Schema, and nothing else:\n"


def _messages(request: base.Request):
    system = request.system
    if request.schema is not None and not request.native_schema:
        schema = json.dumps(request.schema, ensure_ascii=False)
        system = f"{system}\n\n{JSON_PROMPT}{schema}".strip()
    if system:
        yield {"role": "system", "content": system}
    for item in request.items:
        if isinstance(item, UserMessage):
            yield {"role": "user", "content": item.text}
        elif isinstance(item, AssistantMessage):
            yield {"role": "assistant", "content": item.text}
        elif isinstance(item, ModelTurn):
            yield from item.data
        elif isinstance(item, ToolResults):
            for result in item.results:
                yield {"role": "tool", "tool_call_id": result.call_id, "content": result.content}


def _usage(value) -> Usage | None:
    if value is None:
        return None
    details = value.prompt_tokens_details
    cached = (details and details.cached_tokens) or 0
    written = (details and details.cache_write_tokens) or 0
    return Usage(
        input=max(value.prompt_tokens - cached - written, 0),
        cache_read=cached,
        cache_write=written,
        output=value.completion_tokens,
    )


def _unfenced(text: str) -> str:
    """Models asked for JSON in the prompt often wrap it in a Markdown fence."""
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        text = text[3:-3].removeprefix("json").strip()
    return text


def _finish(reason: str | None, refusal: bool, attempts: list) -> None:
    if refusal or reason == "content_filter":
        raise Refused("refusal", attempts=attempts)
    if reason == "length":
        raise OutputTruncated("max_tokens", attempts=attempts)
    if reason not in ("stop", "tool_calls"):
        raise InvalidOutput("unexpected_stop_reason", attempts=attempts)


class CompatibleAdapter:
    def __init__(self, *, api_key: str, base_url: str):
        self._api_key = api_key
        self._base_url = base_url

    def _params(self, request: base.Request) -> dict:
        params = {
            "model": request.model,
            "messages": list(_messages(request)),
            # The older name, which most compatible services understand.
            "max_tokens": request.max_output_tokens,
        }
        if request.effort:
            params["reasoning_effort"] = request.effort
        if request.schema is not None and request.native_schema:
            params["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "answer", "schema": request.schema, "strict": True},
            }
        if request.tools:
            params["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": schema,
                    },
                }
                for tool, schema in zip(request.tools, request.tool_schemas, strict=True)
            ]
        return params

    def image(self, request: base.ImageRequest) -> base.Pictures:
        # Compatible services differ too much here to rely on one (links instead of bytes).
        return base.no_images(request)

    def complete(self, request: base.Request) -> base.Completion:
        try:
            with build_client(self._api_key, self._base_url) as client:
                response = client.chat.completions.create(**self._params(request))
            attempts = base.one_attempt(request.model, _usage(response.usage))
            choice = response.choices[0]
            message = choice.message
            _finish(choice.finish_reason, bool(message.refusal), attempts)
            calls = message.tool_calls or []
            text = message.content or ""
            if request.schema is not None and not request.native_schema:
                text = _unfenced(text)
            return base.Completion(
                text=text,
                tool_calls=[
                    (call.function.name, call.id, base.arguments(call.function.arguments))
                    for call in calls
                ],
                # Extra fields such as `reasoning_content` must go back as they came.
                state=[message.to_dict(mode="json", exclude_none=True)],
                attempts=attempts,
            )
        except openai.OpenAIError as error:
            raise sdk_error(error) from None
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            raise ProviderUnavailable("invalid_response") from None

    def stream(self, request: base.Request):
        started = False
        usage = reason = None
        refused = False
        text = []
        try:
            with build_client(self._api_key, self._base_url) as client:
                params = self._params(request)
                params |= {"stream": True, "stream_options": {"include_usage": True}}
                with client.chat.completions.create(**params) as chunks:
                    for chunk in chunks:
                        started = True
                        usage = _usage(chunk.usage) or usage
                        if not chunk.choices:
                            continue
                        choice = chunk.choices[0]
                        reason = choice.finish_reason or reason
                        refused = refused or bool(getattr(choice.delta, "refusal", None))
                        if choice.delta.content:
                            text.append(choice.delta.content)
                            yield choice.delta.content
            attempts = base.one_attempt(request.model, usage)
            if reason is None:
                raise ProviderUnavailable("stream_cut", attempts=attempts)
            _finish(reason, refused, attempts)
            return base.Completion(text="".join(text), attempts=attempts)
        except openai.OpenAIError as error:
            raise sdk_error(error, started=started) from None
        except httpx2.TransportError as error:
            raise transport_error(error) from None
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            raise ProviderUnavailable("invalid_response") from None
