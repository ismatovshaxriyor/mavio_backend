"""How well a real model finds contradictions. It costs money and only reports.

MAVIO_LIVE_OPENAI_KEY=... uv run pytest -m live -s tests/live/test_fact_eval.py
"""

import os

import pytest

from apps.ai import services
from apps.ai.models import AIModel
from tests import ai_fake
from tests.helpers import make_product, make_user, make_workspace
from tests.live.fact_cases import CASES, evaluate

pytestmark = [pytest.mark.live, pytest.mark.django_db(transaction=True)]


@pytest.mark.parametrize("adapter", ["anthropic", "openai", "gemini"])
def test_contradictions_of_the_routed_model(adapter):
    key = os.environ.get(f"MAVIO_LIVE_{adapter.upper()}_KEY")
    if not key:
        pytest.skip(f"set MAVIO_LIVE_{adapter.upper()}_KEY")
    services.add_known_models(ai_fake.make_credential(adapter, "", key=key))
    AIModel.objects.update(enabled=True)  # they are added switched off
    product = make_product(make_workspace(make_user()))

    result = evaluate(product)

    assert result["failed"] == 0 and sum(result.values()) == len(CASES)
