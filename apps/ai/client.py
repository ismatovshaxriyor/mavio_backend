"""What agent code calls: an alias and three operations. Every provider request made here is
paid for through `apps.usage.services.metered`.

    generate_structured(call, Model, messages) -> Result with `data`, a `Model`
    stream_text(call, messages)                -> str deltas, then one Result
    run_tools(call, messages, tools)           -> one model step; the loop is the caller's
    generate_image(call, prompt)               -> ImageResult: one picture
"""

import logging
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace

from django.conf import settings
from pydantic import BaseModel, ValidationError

from apps.ai import breaker, catalogue, router
from apps.ai.adapters import base
from apps.ai.errors import (
    AINotConfigured,
    BadRequest,
    InvalidCredential,
    InvalidOutput,
    ModelNotFound,
    ProviderUnavailable,
    RateLimited,
)
from apps.ai.models import Adapter, Alias, Capability, Job
from apps.ai.pricing import Price
from apps.ai.schema import json_schema
from apps.ai.types import (
    AssistantMessage,
    ImageResult,
    Item,
    ModelTurn,
    Result,
    Tool,
    ToolCall,
    Usage,
    UserMessage,
)
from apps.usage.services import Estimate, Spend, metered

logger = logging.getLogger(__name__)

# Tokens a provider adds around what we send, such as its tool instructions.
_OVERHEAD = 2000
_REPAIR = "That was not valid: {}\nReply again with the corrected JSON object only."


@dataclass(frozen=True)
class Call:
    """Whose money is spent, and on what. `max_output_tokens` also bounds what is reserved."""

    workspace: object
    alias: str
    operation: str
    product: object = None
    run_ref: str = ""
    viewer: object = None  # the membership of the person who asked, if any
    max_output_tokens: int | None = None
    job: str = field(kw_only=True)  # what the request is for: an `apps.ai.models.Job`

    def __post_init__(self):
        if self.job not in Job.values:
            raise ValueError(f"Unknown AI job: {self.job!r}")


def _request(call, model, items, system, *, schema=None, tools=()) -> base.Request:
    limit = call.max_output_tokens or settings.AI_DEFAULT_MAX_OUTPUT_TOKENS
    known = catalogue.known(model.credential.adapter, model.model_id)
    native = (
        model.credential.adapter != Adapter.OPENAI_COMPATIBLE
        or model.structured_output == Capability.YES
    )
    return base.Request(
        model=model.model_id,
        system=system,
        items=tuple(items),
        max_output_tokens=min(limit, model.max_output_tokens),
        effort=model.default_effort,
        schema=schema,
        tools=tuple(tools),
        tool_schemas=tuple(json_schema(tool.parameters) for tool in tools),
        native_schema=native,
        refusal_fallback=known.refusal_fallback if known else "",
    )


def _prices(model, request) -> dict[str, Price]:
    prices = {model.model_id: Price.of(model)}
    if fallback := request.refusal_fallback:
        row = model.credential.models.filter(model_id=fallback).first()
        entry = row if row and row.is_priced else catalogue.known("anthropic", fallback)
        prices[fallback] = Price.of(entry)
    return prices


def _spend(call, model, fallback) -> Spend:
    return Spend(
        workspace=call.workspace,
        product=call.product,
        operation=call.operation,
        alias=call.alias,
        model_id=model.model_id,
        run_ref=call.run_ref,
        viewer=call.viewer,
        job=call.job,
        adapter=model.credential.adapter,
        credential_id=model.credential_id,
        credential_name=model.credential.name,
        fallback=fallback,
    )


@contextmanager
def _paid(call, model, request, fallback):
    """The context in which one provider request is made and paid for."""
    spend = _spend(call, model, fallback)
    prices = _prices(model, request)
    size = sum(len(part.encode()) for part in base.prompt_parts(request))
    # A token is at least a byte, so the size bounds the count; about three bytes make one.
    upper = size + _OVERHEAD
    highest = sum(p.highest_cost(upper, request.max_output_tokens) for p in prices.values())
    with _metered(model, spend, Estimate(highest, size // 3), prices) as meter:
        yield meter


@contextmanager
def _metered(model, spend, estimate, prices):
    with metered(spend, estimate, prices) as meter:
        try:
            yield meter
        except BadRequest as error:
            # It can mean an account problem (data retention, balance), which only an
            # administrator can see and fix. Never the provider's words.
            logger.error("AI model %s rejected a request (%s)", model.pk, error.code)
            raise


def _result(model, completion, **values) -> Result:
    usage = sum((usage for _, usage in completion.attempts), Usage())
    values.setdefault("stop_reason", "end")
    values.setdefault("text", completion.text)
    return Result(model=model.model_id, usage=usage, **values)


def _parsed(call, model, request, adapter, schema, fallback) -> Result:
    with _paid(call, model, request, fallback) as meter:
        completion = adapter.complete(request)
        meter.attempts = completion.attempts
        try:
            data = schema.model_validate_json(completion.text)
        except ValidationError as error:
            # Where and why only: the message must not repeat the values.
            problems = [
                f"{'.'.join(map(str, item['loc']))}: {item['msg']}" for item in error.errors()
            ]
            raise InvalidOutput(
                "schema_mismatch",
                feedback="; ".join(problems[:10]),
                text=completion.text,
                attempts=completion.attempts,
            ) from None
    return _result(model, completion, data=data)


def _second_try(request, error: InvalidOutput) -> base.Request | None:
    """The one further request an unusable answer is worth, to the same model."""
    if error.code == "schema_enforcement_failed":
        return request
    if not error.feedback:
        return None
    # The history ends with our message, so nothing is prefilled. An empty turn is not accepted.
    repair = (AssistantMessage(error.text or "{}"), UserMessage(_REPAIR.format(error.feedback)))
    return replace(request, items=request.items + repair)


def generate_structured(
    call: Call, schema: type[BaseModel], messages: list[Item], *, system: str = ""
) -> Result:
    wire_schema = json_schema(schema)
    failover = router.Failover(call.alias, "structured_output", call.job)
    for model in failover:
        fallback = failover.is_fallback(model)
        try:
            adapter = router.adapter_for(model.credential)
            request = _request(call, model, messages, system, schema=wire_schema)
            try:
                result = _parsed(call, model, request, adapter, schema, fallback)
            except InvalidOutput as error:
                second = _second_try(request, error)
                if second is None:
                    raise
                try:
                    result = _parsed(call, model, second, adapter, schema, fallback)
                except router.FALL_THROUGH as second_error:
                    # This model had already answered, so no other one is asked.
                    failover.failed(model, second_error)
                    raise error from None
        except router.FALL_THROUGH as error:
            failover.failed(model, error)
            continue
        breaker.succeeded(model.pk)
        return result
    failover.give_up()


def stream_text(call: Call, messages: list[Item], *, system: str = "") -> Iterator[str | Result]:
    """Yields the text as it arrives and then the `Result`. Another model is tried only while
    nothing has been yielded. Close the iterator if you stop early, so the cost is settled."""
    failover = router.Failover(call.alias, "streaming", call.job)
    for model in failover:
        delivered = False
        try:
            adapter = router.adapter_for(model.credential)
            request = _request(call, model, messages, system)
            paid = _paid(call, model, request, failover.is_fallback(model))
            with paid as meter, closing(adapter.stream(request)) as events:
                while True:
                    try:
                        delta = next(events)
                    except StopIteration as stop:
                        completion = stop.value
                        break
                    delivered = True
                    meter.output_characters += len(delta)
                    yield delta
                meter.attempts = completion.attempts
        except router.FALL_THROUGH as error:
            failover.failed(model, error)
            if delivered:
                raise
            continue
        breaker.succeeded(model.pk)
        yield _result(model, completion)
        return
    failover.give_up()


def _tool_calls(completion, tools) -> tuple[ToolCall, ...]:
    by_name = {tool.name: tool for tool in tools}
    calls = []
    for name, call_id, arguments in completion.tool_calls:
        value = None
        if name in by_name and arguments is not None:
            try:
                value = by_name[name].parameters.model_validate(arguments)
            except ValidationError:
                pass
        calls.append(ToolCall(call_id, name, value))
    return tuple(calls)


def _step(call, model, messages, tools, system, fallback) -> Result:
    adapter = router.adapter_for(model.credential)
    request = _request(call, model, messages, system, tools=tools)
    with _paid(call, model, request, fallback) as meter:
        completion = adapter.complete(request)
        meter.attempts = completion.attempts
    calls = _tool_calls(completion, tools)
    return _result(
        model,
        completion,
        stop_reason="tool_calls" if calls else "end",
        tool_calls=calls,
        turn=ModelTurn(str(model.pk), completion.state),
    )


def run_tools(call: Call, messages: list[Item], tools: list[Tool], *, system: str = "") -> Result:
    """One model step. Once `messages` holds a `ModelTurn`, the loop stays with its model."""
    pinned = {item.model_ref for item in messages if isinstance(item, ModelTurn)}
    if pinned:
        if len(pinned) > 1:
            raise ValueError("A tool loop cannot change its model.")
        model = router.usable_models().filter(pk=pinned.pop()).first()
        if model is None:
            raise AINotConfigured()
        first = router.candidates(call.alias, "tools", call.job)[:1]
        try:
            return _step(call, model, messages, tools, system, first != [model])
        except InvalidCredential as error:
            router.alert_invalid(model.credential, error.code)
            raise
        except ModelNotFound as error:
            router.alert_missing(model, error.code)
            raise
        except (ProviderUnavailable, RateLimited):
            breaker.failed(model.pk)
            raise
    failover = router.Failover(call.alias, "tools", call.job)
    for model in failover:
        try:
            fallback = failover.is_fallback(model)
            result = _step(call, model, messages, tools, system, fallback)
        except router.FALL_THROUGH as error:
            failover.failed(model, error)
            continue
        breaker.succeeded(model.pk)
        return result
    failover.give_up()


def _drawn(call, model, adapter, prompt, aspect_ratio, fallback) -> ImageResult:
    """One paid request for one picture."""
    by_the_piece = model.price_per_image is not None
    limit = call.max_output_tokens or settings.AI_DEFAULT_MAX_OUTPUT_TOKENS
    request = base.ImageRequest(
        model=model.model_id,
        prompt=prompt,
        aspect_ratio=aspect_ratio,
        max_output_tokens=min(limit, model.max_output_tokens),
        image_tokens=0 if by_the_piece else model.image_max_tokens,
    )
    price = Price.of(model)
    size = len(prompt.encode())
    highest = price.highest_cost(
        size + _OVERHEAD, request.max_output_tokens, request.image_tokens, 1
    )
    estimate = Estimate(highest, size // 3, image_tokens=request.image_tokens, images=1)
    spend = _spend(call, model, fallback)
    with _metered(model, spend, estimate, {model.model_id: price}) as meter:
        pictures = adapter.image(request)
        if by_the_piece and pictures.images and not pictures.attempts:
            # Nothing else has to be reported to know what it cost.
            pictures.attempts = [(model.model_id, Usage(images=len(pictures.images)))]
        meter.attempts = pictures.attempts
        if not pictures.images:
            raise InvalidOutput("no_image", attempts=pictures.attempts)
    usage = sum((usage for _, usage in pictures.attempts), Usage())
    return ImageResult(model=model.model_id, usage=usage, data=pictures.images[0])


def generate_image(call: Call, prompt: str, *, aspect_ratio: str = "1:1") -> ImageResult:
    """One picture. A refusal or an unusable answer is never taken to another model."""
    if call.alias != Alias.IMAGE:
        raise ValueError("Pictures are asked of the image alias only.")
    failover = router.Failover(call.alias, "image", call.job)
    for model in failover:
        try:
            adapter = router.adapter_for(model.credential)
            fallback = failover.is_fallback(model)
            result = _drawn(call, model, adapter, prompt, aspect_ratio, fallback)
        except router.FALL_THROUGH as error:
            failover.failed(model, error)
            continue
        breaker.succeeded(model.pk)
        return result
    failover.give_up()
