"""Which model answers an alias, and what happens when it cannot.

The next model is tried only when this one is unreachable or rate limited, its credential is
refused or out of credit, or the model is not found. A refusal is never taken to another vendor,
and neither is a bad request or an unusable answer.
"""

import logging

from django.utils import timezone

from apps.ai import adapters, breaker
from apps.ai.endpoints import is_allowed_base_url
from apps.ai.errors import (
    AINotConfigured,
    InvalidCredential,
    ModelNotFound,
    ProviderUnavailable,
    RateLimited,
)
from apps.ai.models import (
    IMAGE_ADAPTERS,
    Adapter,
    AIModel,
    Capability,
    CheckStatus,
    ModelRoute,
    ProviderCredential,
)
from apps.core import crypto

logger = logging.getLogger(__name__)

FALL_THROUGH = (ProviderUnavailable, RateLimited, InvalidCredential, ModelNotFound)


def usable_models():
    return AIModel.objects.select_related("credential").filter(
        enabled=True,
        input_price__isnull=False,
        output_price__isnull=False,
        credential__enabled=True,
        credential__workspace=None,
    )


def can(model: AIModel, capability: str) -> bool:
    """`image` is answered by image models alone, and they answer nothing else."""
    makes_images = model.image_output == Capability.YES
    if capability == "image":
        priced = model.image_output_price is not None or model.price_per_image is not None
        return makes_images and priced and model.credential.adapter in IMAGE_ADAPTERS
    if makes_images:
        return False
    if model.credential.adapter != Adapter.OPENAI_COMPATIBLE:
        return getattr(model, capability) != Capability.NO
    # A compatible server has to prove tools and streaming; JSON can be asked for in the prompt.
    return capability == "structured_output" or getattr(model, capability) == Capability.YES


def candidates(alias: str, capability: str, job: str) -> list[AIModel]:
    """The job's own models in their order, then the alias's general route; none twice."""
    models = {model.pk: model for model in usable_models()}
    routed = ModelRoute.objects.filter(alias=alias, job__in={job, ""}, model_id__in=models)
    ordered = sorted(
        routed.values_list("job", "position", "model_id"), key=lambda row: (row[0] == "", row[1])
    )
    found = dict.fromkeys(models[pk] for _, _, pk in ordered)
    return [model for model in found if can(model, capability)]


def adapter_for(credential: ProviderCredential):
    if credential.adapter == Adapter.OPENAI_COMPATIBLE:
        if not is_allowed_base_url(credential.base_url):
            logger.error("AI credential %s: its base URL is not allowed", credential.pk)
            raise ProviderUnavailable("base_url_not_allowed", billed=False)
    try:
        key = crypto.decrypt(credential.encrypted_key)
    except crypto.DecryptionError:
        raise InvalidCredential("key_unreadable", billed=False) from None
    return adapters.build(credential.adapter, api_key=key, base_url=credential.base_url)


def alert_invalid(credential: ProviderCredential, code: str) -> None:
    breaker.trip(credential.pk)
    logger.error("AI credential %s was refused (%s): check it in the admin", credential.pk, code)
    ProviderCredential.objects.filter(pk=credential.pk).update(
        check_status=CheckStatus.FAILED,
        check_result={"error": code},
        checked_at=timezone.now(),
    )


def alert_missing(model: AIModel, code: str) -> None:
    breaker.trip(model.pk)
    logger.error("AI model %s was not found (%s): check its id in the admin", model.pk, code)


class Failover:
    """The candidates of one call, in order. Report each failure to `failed`; when the loop
    runs out, call `give_up`."""

    def __init__(self, alias: str, capability: str, job: str):
        self.models = candidates(alias, capability, job)
        if not self.models:
            raise AINotConfigured()
        self._refused_credentials = set()
        self._missing_models = False
        self._error = None

    def is_fallback(self, model: AIModel) -> bool:
        """Whether an earlier candidate failed or was skipped."""
        return model.pk != self.models[0].pk

    def __iter__(self):
        for model in self.models:
            # Refused earlier, in this call or a recent one.
            if model.credential_id in self._refused_credentials or breaker.is_open(
                model.credential_id
            ):
                self._refused_credentials.add(model.credential_id)
            elif not breaker.is_open(model.pk):
                yield model

    def failed(self, model: AIModel, error) -> None:
        if isinstance(error, InvalidCredential):
            self._refused_credentials.add(model.credential_id)
            alert_invalid(model.credential, error.code)
            return
        if isinstance(error, ModelNotFound):
            self._missing_models = True
            alert_missing(model, error.code)
            return
        breaker.failed(model.pk)
        logger.warning("AI model %s failed: %s", model.pk, error.code)
        self._error = error

    def give_up(self):
        if self._error is not None:
            raise self._error
        if self._refused_credentials or self._missing_models:
            raise AINotConfigured()
        raise ProviderUnavailable("circuit_open", billed=False)
