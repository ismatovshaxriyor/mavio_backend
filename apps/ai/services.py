"""Changes to the AI configuration. Everything here is called from the admin."""

from dataclasses import asdict

from django.db import transaction
from django.views.decorators.debug import sensitive_variables

from apps.ai import catalogue
from apps.ai.models import AIModel, ModelRoute, ProviderCredential
from apps.core import crypto


@sensitive_variables()
def set_key(credential: ProviderCredential, key: str) -> None:
    credential.encrypted_key = crypto.encrypt(key)
    credential.key_last4 = crypto.mask(key)


def clear_check(credential: ProviderCredential) -> None:
    credential.check_status = ""
    credential.check_result = None
    credential.checked_at = None


@transaction.atomic
def add_known_models(credential: ProviderCredential) -> list[AIModel]:
    """Create the catalogue's models the credential lacks, disabled, and give each a place in the
    default order of a route that has no such model yet."""
    ProviderCredential.objects.select_for_update().get(pk=credential.pk)
    created = []
    for entry in catalogue.MODELS:
        if entry.adapter != credential.adapter:
            continue
        fields = asdict(entry)
        for name in ("adapter", "model_id", "source", "refusal_fallback"):
            fields.pop(name)
        model, is_new = AIModel.objects.get_or_create(
            credential=credential, model_id=entry.model_id, defaults=fields
        )
        if is_new:
            created.append(model)
        for alias, order in catalogue.DEFAULT_ROUTES.items():
            if entry.model_id in order:
                _route(alias, model, order.index(entry.model_id) * 10 + 10)
    return created


def _route(alias, model, position):
    routes = ModelRoute.objects.filter(alias=alias, job="")
    if routes.filter(model__model_id=model.model_id, model__credential__workspace=None).exists():
        return
    taken = set(routes.values_list("position", flat=True))
    while position in taken:
        position += 1
    ModelRoute.objects.create(alias=alias, model=model, position=position)
