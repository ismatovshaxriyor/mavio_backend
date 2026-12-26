"""Real requests to real providers. They cost money: deselected by default, and each needs a key
given for this purpose, such as MAVIO_LIVE_ANTHROPIC_KEY. No other credential is used.

    MAVIO_LIVE_OPENAI_KEY=... uv run pytest -m live
"""

import os

import pytest

from apps.ai import catalogue, check, services
from apps.ai.models import AIModel, ModelRoute
from tests import ai_fake

pytestmark = [pytest.mark.live, pytest.mark.django_db]


@pytest.mark.parametrize("adapter", ["anthropic", "openai", "gemini", "openai_compatible"])
def test_the_check_against_the_real_service(adapter):
    prefix = f"MAVIO_LIVE_{adapter.upper()}"
    key = os.environ.get(f"{prefix}_KEY")
    base_url = os.environ.get(f"{prefix}_BASE_URL", "")
    model_id = os.environ.get(f"{prefix}_MODEL", "")
    if adapter == "openai_compatible" and not (base_url and model_id):
        pytest.skip(f"set {prefix}_BASE_URL and {prefix}_MODEL")
    if not key:
        pytest.skip(f"set {prefix}_KEY")
    credential = ai_fake.make_credential(adapter, base_url, key=key)
    if adapter == "openai_compatible":
        ai_fake.make_model(credential, model_id, default_effort="")
    else:
        # The cheapest model of the provider is enough to prove the wire format.
        services.add_known_models(credential)
        cheapest = min(
            (m for m in catalogue.MODELS if m.adapter == adapter and m.image_output != "yes"),
            key=lambda m: m.output_price,
        )
        ModelRoute.objects.all().delete()
        AIModel.objects.exclude(model_id=cheapest.model_id).delete()
    check.run(credential)
    credential.refresh_from_db()
    assert credential.check_status == "ok", credential.check_result
    for codes in credential.check_result["models"].values():
        assert set(codes.values()) == {"ok"}, credential.check_result
