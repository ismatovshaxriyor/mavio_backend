"""Tiny real requests that show what a credential's models can do. Run by an administrator only;
they cost money, which is recorded as platform spending and charged to no workspace."""

import logging
from contextlib import closing, contextmanager
from decimal import Decimal

from django.core.files.base import ContentFile
from django.utils import timezone
from pydantic import BaseModel

from apps.ai import breaker, router
from apps.ai.adapters import base
from apps.ai.errors import AIError, BadRequest, InvalidCredential, InvalidOutput
from apps.ai.models import Adapter, Capability, CheckStatus, ProviderCredential
from apps.ai.pricing import Price
from apps.ai.schema import json_schema
from apps.ai.types import Tool, Usage, UserMessage
from apps.content import images
from apps.core.errors import APIError
from apps.usage.services import platform_metered

logger = logging.getLogger(__name__)

MAX_OUTPUT = 2048
MAX_IMAGE_OUTPUT = 4096


class Ping(BaseModel):
    ok: bool


def _code(error: AIError) -> str:
    return f"{type(error).__name__}: {error.code}"


class _Probe:
    def __init__(self, adapter, model):
        self.adapter = adapter
        self.model = model
        self.cost = Decimal(0)

    def request(self, prompt, **values) -> base.Request:
        effort = self.model.default_effort
        if effort and self.model.credential.adapter != Adapter.OPENAI_COMPATIBLE:
            effort = "low"
        return base.Request(
            model=self.model.model_id,
            system="",
            items=(UserMessage(prompt),),
            max_output_tokens=min(MAX_OUTPUT, self.model.max_output_tokens),
            effort=effort,
            **values,
        )

    @contextmanager
    def paid(self, request):
        """One request, recorded as platform spending however it ends."""
        if isinstance(request, base.ImageRequest):
            unheard = Usage(
                input=len(request.prompt.encode()) // 3, image=request.image_tokens, images=1
            )
        else:
            unheard = Usage(
                input=sum(len(part.encode()) for part in base.prompt_parts(request)) // 3
            )
        price = Price.of(self.model)
        meter = None
        try:
            with platform_metered(
                self.model.credential, self.model.model_id, price, unheard
            ) as meter:
                yield meter
        finally:
            if meter is not None:
                self.cost += meter.cost

    def complete(self, request):
        with self.paid(request) as meter:
            completion = self.adapter.complete(request)
            meter.attempts = completion.attempts
        return completion

    def image(self):
        """One picture, the cheapest way to ask for one."""
        by_the_piece = self.model.price_per_image is not None
        request = base.ImageRequest(
            model=self.model.model_id,
            prompt="A plain blue circle on a white background.",
            quality="low",
            max_output_tokens=min(MAX_IMAGE_OUTPUT, self.model.max_output_tokens),
            image_tokens=0 if by_the_piece else self.model.image_max_tokens or 0,
        )
        with self.paid(request) as meter:
            pictures = self.adapter.image(request)
            if by_the_piece and pictures.images and not pictures.attempts:
                usage = Usage(images=len(pictures.images))
                pictures.attempts = [(self.model.model_id, usage)]
            meter.attempts = pictures.attempts
            if not pictures.images:
                raise InvalidOutput("no_image", attempts=pictures.attempts)
        try:
            images.read(ContentFile(pictures.images[0]))
        except APIError:
            raise InvalidOutput("unreadable_image") from None

    def connection(self):
        self.complete(self.request("Reply with the word: ready"))

    def structured_output(self):
        request = self.request("Set ok to true.", schema=json_schema(Ping))
        completion = self.complete(request)
        try:
            Ping.model_validate_json(completion.text)
        except ValueError:
            raise InvalidOutput("schema_mismatch") from None

    def tools(self):
        tool = Tool("ping", "Report that you can call tools.", Ping)
        request = self.request(
            "Call the ping tool with ok set to true.",
            tools=(tool,),
            tool_schemas=(json_schema(Ping),),
        )
        if not self.complete(request).tool_calls:
            raise InvalidOutput("no_tool_call")

    def streaming(self):
        request = self.request("Count from 1 to 5.")
        deltas = 0
        with self.paid(request) as meter, closing(self.adapter.stream(request)) as events:
            while True:
                try:
                    delta = next(events)
                except StopIteration as stop:
                    meter.attempts = stop.value.attempts
                    break
                deltas += 1
                meter.output_characters += len(delta)
        if not deltas:
            raise InvalidOutput("no_text")


def _check_model(probe: _Probe, codes: dict) -> dict:
    """Fills `codes` and returns the capability flags that are now certain."""
    flags = {}
    if probe.model.image_output == Capability.YES:
        # An image model is asked for nothing but an image.
        if probe.model.image_output_price is None and probe.model.price_per_image is None:
            codes["connection"] = "no_image_price"
            return flags
        try:
            probe.image()
        except AIError as error:
            codes["connection"] = codes["image_output"] = _code(error)
            if isinstance(error, InvalidCredential):
                raise
        else:
            codes["connection"] = codes["image_output"] = "ok"
        return flags
    try:
        probe.connection()
    except AIError as error:
        codes["connection"] = _code(error)
        if isinstance(error, InvalidCredential):
            raise
        return flags
    codes["connection"] = "ok"
    for name in ("structured_output", "tools", "streaming"):
        try:
            getattr(probe, name)()
        except AIError as error:
            codes[name] = _code(error)
            # Only an answer about the capability itself settles it; an outage does not.
            if isinstance(error, BadRequest | InvalidOutput):
                flags[name] = Capability.NO
        else:
            codes[name] = "ok"
            flags[name] = Capability.YES
    return flags


def run(credential: ProviderCredential) -> None:
    key_and_url = (credential.encrypted_key, credential.base_url)
    results, cost, ok = {}, Decimal(0), True
    models = [model for model in credential.models.order_by("model_id") if model.is_priced]
    error_code = None if models else "no_priced_models"
    try:
        adapter = router.adapter_for(credential) if models else None
        for model in models:
            probe = _Probe(adapter, model)
            codes = results[model.model_id] = {}
            try:
                flags = _check_model(probe, codes)
            finally:
                cost += probe.cost
            ok = ok and codes["connection"] == "ok"
            if flags:
                type(model).objects.filter(pk=model.pk).update(**flags, updated_at=timezone.now())
    except AIError as error:
        error_code = _code(error)
    result = {"models": results, "cost_usd": f"{cost:.6f}"}
    if error_code:
        result["error"] = error_code
    logger.info("AI credential %s checked, cost %s USD", credential.pk, result["cost_usd"])
    # Not if the key or the address was changed while the check ran.
    ok = ok and not error_code
    if ok:
        breaker.forget_credential(credential)
    ProviderCredential.objects.filter(
        pk=credential.pk, encrypted_key=key_and_url[0], base_url=key_and_url[1]
    ).update(
        check_status=CheckStatus.OK if ok else CheckStatus.FAILED,
        check_result=result,
        checked_at=timezone.now(),
    )
