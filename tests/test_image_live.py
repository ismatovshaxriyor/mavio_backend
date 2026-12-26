"""One real picture from the real service. It costs money (about 0.04 USD): deselected by
default, and it needs a key given for this purpose. No other credential is used.

    MAVIO_LIVE_GEMINI_KEY=... uv run pytest -m live tests/test_image_live.py -s

MAVIO_LIVE_IMAGE_MODEL picks another model of the catalogue. It prints what the request cost and
what was reported, to compare with the provider's console: the image prices in the catalogue are
still to be confirmed. The picture is written to the file it names, to be looked at.
"""

import os
from pathlib import Path

import pytest

from apps.agent.prompts import image as prompts
from apps.ai import client as ai
from apps.ai import services
from apps.ai.models import AIModel, Alias, Job, ModelRoute
from apps.content import images
from apps.usage.models import UsageRecord
from tests import ai_fake
from tests.helpers import make_user, make_workspace

pytestmark = [pytest.mark.live, pytest.mark.django_db(transaction=True)]


def test_one_picture_from_the_real_service(tmp_path):
    key = os.environ.get("MAVIO_LIVE_GEMINI_KEY")
    if not key:
        pytest.skip("set MAVIO_LIVE_GEMINI_KEY")
    wanted = os.environ.get("MAVIO_LIVE_IMAGE_MODEL", "gemini-3.1-flash-lite-image")
    services.add_known_models(ai_fake.make_credential("gemini", key=key))
    AIModel.objects.filter(model_id=wanted).update(enabled=True)
    ModelRoute.objects.exclude(model__model_id=wanted).delete()
    call = ai.Call(
        make_workspace(make_user()),
        Alias.IMAGE,
        "content_generation",
        job=Job.IMAGE,
        max_output_tokens=4096,
    )
    scene = "A warm flat drawing of a small bakery window at sunrise, bread on wooden shelves."

    result = ai.generate_image(call, prompts.draw(scene, ""))

    from django.core.files.base import ContentFile

    picture = images.read(ContentFile(result.data))
    target = Path(os.environ.get("MAVIO_LIVE_IMAGE_OUT") or tmp_path / "picture.jpg")
    target.write_bytes(picture.data)
    record = UsageRecord.objects.get()
    print(
        f"\n{record.model_id}: {picture.width}x{picture.height}, {len(picture.data)} bytes, "
        f"{record.status}\ninput {record.input_tokens}, text output {record.output_tokens}, "
        f"image tokens {record.image_tokens}, cost {record.cost} USD\npicture: {target}"
    )
    # The bound that money is reserved by has to hold.
    assert record.status == "recorded"
    assert record.image_tokens <= AIModel.objects.get(model_id=wanted).image_max_tokens
