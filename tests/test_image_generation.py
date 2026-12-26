"""A picture for a post: proposed by a run, on the post only when a person accepts it, and every
request paid for."""

import io
import json
from datetime import timedelta
from decimal import Decimal
from threading import Barrier, Thread
from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection
from django.utils import timezone
from PIL import Image, PngImagePlugin

from apps.agent import tasks
from apps.agent.models import AgentRun
from apps.agent.pipelines import draw_image
from apps.ai import check, router, transport
from apps.ai import client as ai
from apps.ai.errors import AINotConfigured, BadRequest
from apps.ai.models import AIModel, Alias, Job, ModelRoute, ProviderCredential
from apps.content import proposals, telegram
from apps.content.models import Content, ContentImage, ContentImageProposal
from apps.core import files
from apps.core.errors import APIError
from apps.usage.models import Budget, PlatformRecord, UsageRecord, UsageReservation
from tests import ai_fake
from tests.agent_helpers import answer, get_run, retry, url, world
from tests.helpers import assert_error, make_user, make_workspace
from tests.product_helpers import image_bytes, make_fact, png_upload

pytestmark = pytest.mark.django_db

GEMINI, OPENAI_WIRE = ai_fake.WIRES["gemini"], ai_fake.WIRES["openai"]
PICTURE = image_bytes((64, 64), "JPEG")
# 100 input at 1.5, 10 thought at 7.5, 1120 image tokens at 30, per million.
COST = Decimal("0.033825")


def idea(**changes):
    return {
        "needs_real_photo": False,
        "picture": "A warm flat drawing of a morning table, soft colours.",
        "exact_words": "",
        **changes,
    }


def image_model(adapter="gemini", model_id="gemini-nano-banana-3", position=10, **values):
    fields = {
        "image_output": "yes",
        "image_output_price": "30",
        "image_max_tokens": 1120,
        "input_price": "1.5",
        "output_price": "7.5",
        "cache_read_price": None,
        "cache_write_price": None,
        "default_effort": "",
        **values,
    }
    credential = ai_fake.make_credential(adapter, name=f"{adapter}-{model_id}")
    model = ai_fake.make_model(credential, model_id, **fields)
    ai_fake.route(model, position, aliases=[Alias.IMAGE])
    return model


@pytest.fixture
def painter(provider, monkeypatch):
    """A fake Gemini with an image model; `provider` answers the text calls."""
    with ai_fake.serve() as server:
        monkeypatch.setitem(transport.BASE_URLS, "gemini", server.url)
        image_model()
        yield server


def a_post(body="Fresh bread every morning, from seven.", website=""):
    _, client, product = world(website=website)
    make_fact(product, value="The bakery opens at seven")
    response = client.post(url(product, "/content"), {"title": "A post", "body": body})
    return client, product, Content.objects.get(pk=response.json()["id"])


def path(product, content, tail=""):
    return url(product, f"/content/{content.pk}{tail}")


def propose(client, product, content, deliver, wish="", version=None):
    content.refresh_from_db()
    body = {"version": version or content.current_version, "wish": wish}
    with deliver():
        response = client.post(path(product, content, "/image-proposals"), body)
    assert response.status_code == 202, response.content
    return client.get(path(product, content, f"/image-proposals/{response.json()['id']}")).json()


def stored(image: ContentImage) -> bytes:
    with files.storage().open(image.file) as file:
        return file.read()


def recompute():
    out = io.StringIO()
    call_command("check_usage_costs", stdout=out)
    return out.getvalue()


def test_a_picture_is_proposed_and_the_post_is_left_alone(provider, painter, deliver):
    client, product, content = a_post()
    provider.queue(answer(idea()))
    painter.queue(GEMINI.image(PICTURE))

    proposal = propose(client, product, content, deliver, wish="issiq non, ertalabki 🥐 kayfiyat")

    assert (proposal["status"], proposal["base_version"], proposal["outdated"]) == (
        "ready",
        1,
        False,
    )
    assert proposal["image"]["source"] == "generated" and proposal["fits_caption"]
    assert "illustration" in proposal["notes"][0]
    content.refresh_from_db()
    assert content.current_version == 1 and content.versions.get().image is None
    shown = client.get(path(product, content, f"/image-proposals/{proposal['id']}/image"))
    assert shown.status_code == 200 and shown["Content-Type"] == "image/jpeg"
    assert shown["X-Content-Type-Options"] == "nosniff"

    [sent] = painter.bodies()
    assert sent["store"] is False and sent["model"] == "gemini-nano-banana-3"
    assert sent["response_format"] == {
        "type": "image",
        "aspect_ratio": "1:1",
        "image_size": "1K",
        "mime_type": "image/jpeg",
    }
    # The image model gets the rules and the description, not the person's own words.
    told = json.dumps(sent["input"])
    assert "No logos" in told and "morning table" in told and "No text" in told
    assert "kayfiyat" not in told and "kayfiyat" in json.dumps(provider.bodies())

    records = {record.alias: record for record in UsageRecord.objects.all()}
    drawn = records[Alias.IMAGE]
    assert (drawn.job, drawn.images, drawn.image_tokens) == (Job.IMAGE, 1, 1120)
    assert (drawn.input_rate, drawn.output_rate, drawn.image_rate) == (
        Decimal("1.5"),
        Decimal("7.5"),
        30,
    )
    assert (drawn.output_tokens, drawn.cost, drawn.status) == (10, COST, "recorded")
    assert records[Alias.REASONING].job == Job.IMAGE
    assert not UsageReservation.objects.exists()
    assert "2 checked, 0 differ" in recompute()


@pytest.mark.parametrize(
    "wish, said, written",
    [
        ("eshikka 'Ochiq' deb yozib ber iltimos", "Ochiq", "Ochiq"),
        ("напиши крупно «СКИДКА 20%» плиз!!!", "СКИДКА 20%", "СКИДКА 20%"),
        ("pls put the words Grand Opening on it", "grand opening", "grand opening"),
        # Words the model made up are not written.
        ("something cheerful for our gym", "Best Gym In Town", ""),
        ("", "Sale", ""),
    ],
)
def test_words_are_written_only_if_the_person_wrote_them(
    provider, painter, deliver, wish, said, written
):
    client, product, content = a_post()
    provider.queue(answer(idea(exact_words=said)))
    painter.queue(GEMINI.image(PICTURE))

    proposal = propose(client, product, content, deliver, wish=wish)

    told = painter.bodies()[0]["input"][0]["content"][0]["text"]
    assert (f"exactly, in these letters: {written}" in told) is bool(written)
    assert ("No text, letters or numbers" in told) is not bool(written)
    assert len(proposal["notes"]) == (2 if written else 1)


@pytest.mark.parametrize(
    "language, wish, said",
    [
        ("uz", "klinikamizning o'zini ko'rsat, shifokorlar bilan", "haqiqiy surat kerak"),
        ("ru", "покажи наш настоящий торт на фото", "настоящее фото"),
        ("en-US", "show our actual studio and team", "real photo"),
    ],
)
def test_what_needs_a_real_photo_is_not_drawn(provider, painter, deliver, language, wish, said):
    _, client, product = world()
    type(product.workspace).objects.filter(pk=product.workspace.pk).update(
        default_language=language
    )
    made = client.post(url(product, "/content"), {"title": "A post", "body": "Come and see."})
    content = Content.objects.get(pk=made.json()["id"])
    provider.queue(answer(idea(needs_real_photo=True, picture="")))

    response = propose(client, product, content, deliver, wish=wish)

    assert response["status"] == "needs_photo" and response["image"] is None
    assert said in response["notes"][0]
    assert painter.requests == [] and not ContentImage.objects.exists()


def test_accepting_makes_a_new_version_and_ends_the_approval(provider, painter, deliver):
    client, product, content = a_post()
    assert client.post(path(product, content, "/approve"), {"version": 1}).status_code == 200
    provider.queue(answer(idea()))
    painter.queue(GEMINI.image(PICTURE))
    proposal = propose(client, product, content, deliver)
    one = path(product, content, f"/image-proposals/{proposal['id']}")
    # Proposing changes nothing: the approval stands.
    assert client.get(path(product, content)).json()["status"] == "approved"

    assert_error(client.post(f"{one}/accept", {"version": 9}), 409, "version_conflict")
    accepted = client.post(f"{one}/accept", {"version": 1}).json()

    assert (accepted["current_version"], accepted["status"], accepted["approval"]) == (
        2,
        "draft",
        None,
    )
    assert accepted["version"]["image"]["source"] == "generated"
    assert accepted["version"]["preview"]["limit"] == telegram.CAPTION_LIMIT
    assert_error(client.post(f"{one}/accept", {"version": 2}), 409, "proposal_not_ready")
    assert_error(client.post(f"{one}/dismiss"), 409, "proposal_not_ready")
    copy = client.post(path(product, content, "/duplicate")).json()
    assert copy["version"]["image"]["source"] == "generated"
    uploaded = client.post(
        path(product, content, "/image"), {"version": 2, "file": png_upload()}, format="multipart"
    ).json()
    assert uploaded["version"]["image"]["source"] == "uploaded"


def test_a_dismissed_picture_goes_with_its_file(provider, painter, deliver):
    client, product, content = a_post()
    provider.queue(answer(idea()))
    painter.queue(GEMINI.image(PICTURE))
    proposal = propose(client, product, content, deliver)
    name = ContentImage.objects.get().file
    one = path(product, content, f"/image-proposals/{proposal['id']}")

    with deliver():
        gone = client.post(f"{one}/dismiss").json()

    assert (gone["status"], gone["image"]) == ("dismissed", None)
    assert not ContentImage.objects.exists() and not files.storage().exists(name)
    assert client.get(f"{one}/image").status_code == 404
    assert client.get(path(product, content)).json()["open_image_proposals"] == []


def test_pictures_nobody_took_are_deleted_after_a_week(provider, painter, deliver):
    client, product, content = a_post()
    taken = None
    for number in range(3):
        provider.queue(answer(idea()))
        painter.queue(GEMINI.image(PICTURE))
        made = propose(client, product, content, deliver)
        if number == 0:
            one = path(product, content, f"/image-proposals/{made['id']}")
            client.post(f"{one}/accept", {"version": 1})
            taken = ContentImageProposal.objects.get(pk=made["id"]).image
    names = list(ContentImage.objects.values_list("file", flat=True))
    soon, later = timezone.now() + timedelta(days=6), timezone.now() + timedelta(days=8)

    assert proposals.expire(soon) == 0
    with deliver():
        assert proposals.expire(later) == 2

    assert list(ContentImage.objects.values_list("pk", flat=True)) == [taken.pk]
    assert [files.storage().exists(name) for name in names].count(True) == 1
    assert ContentImageProposal.objects.get().status == "accepted"


def test_the_caption_limit_is_said_before_accepting(provider, painter, deliver):
    client, product, content = a_post(body="x" * 1100)
    provider.queue(answer(idea()))
    painter.queue(GEMINI.image(PICTURE))

    proposal = propose(client, product, content, deliver)

    assert (proposal["fits_caption"], proposal["caption_length"], proposal["caption_limit"]) == (
        False,
        1100,
        1024,
    )


SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


def huge():
    output = io.BytesIO()
    Image.new("1", (6000, 5000)).save(output, "PNG")
    return output.getvalue()


@pytest.mark.parametrize(
    "data",
    [b"", b"\xff\xd8\xff broken", PICTURE[:40], b"<html>blocked</html>", SVG, huge(), "%%%", None],
    ids=["empty", "broken", "cut", "html", "svg", "huge", "not-base64", "no-image"],
)
def test_what_is_not_a_usable_picture_is_refused_and_still_paid(provider, painter, deliver, data):
    client, product, content = a_post()
    provider.queue(answer(idea()))
    painter.queue(GEMINI.image(data))

    proposal = propose(client, product, content, deliver)

    assert proposal["status"] == "failed" and proposal["image"] is None
    assert AgentRun.objects.get().error_code == "ai_invalid_output"
    assert not ContentImage.objects.exists()
    drawn = UsageRecord.objects.get(alias=Alias.IMAGE)
    assert drawn.cost > 0 and len(painter.requests) == 1


def test_nothing_but_pixels_is_stored(provider, painter, deliver):
    client, product, content = a_post()
    meta, output = PngImagePlugin.PngInfo(), io.BytesIO()
    meta.add_text("prompt", "SECRET-PROMPT")
    Image.new("RGB", (32, 32), "red").save(output, "PNG", pnginfo=meta)
    provider.queue(answer(idea()))
    painter.queue(GEMINI.image(output.getvalue()))

    propose(client, product, content, deliver)

    assert b"SECRET-PROMPT" not in stored(ContentImage.objects.get())


@pytest.mark.parametrize("billed", [False, True])
def test_a_refusal_goes_to_no_other_model(provider, painter, deliver, billed):
    client, product, content = a_post()
    # The text provider's server is also where this one would be asked for a picture.
    image_model("openai", "second-image", position=20)
    provider.queue(answer(idea()), OPENAI_WIRE.image(PICTURE))
    refused = GEMINI.image(None, status="failed", errors=[{"code": "image_safety"}])
    painter.queue(refused if billed else GEMINI.error(400, code="image_safety"))

    propose(client, product, content, deliver)

    assert [path for path, _, _ in provider.requests] == ["/v1/responses"]
    assert AgentRun.objects.get().error_code == "ai_refused"
    assert UsageRecord.objects.filter(alias=Alias.IMAGE).count() == int(billed)


def test_an_outage_goes_to_the_next_image_model(provider, painter, deliver):
    client, product, content = a_post()
    # The text provider's server also speaks the Images API.
    image_model("openai", "second-image", position=20)
    provider.queue(answer(idea()), OPENAI_WIRE.image(PICTURE))
    painter.queue(GEMINI.error(503))

    proposal = propose(client, product, content, deliver)

    assert proposal["status"] == "ready"
    drawn = UsageRecord.objects.get(alias=Alias.IMAGE)
    assert (drawn.adapter, drawn.fallback, drawn.image_tokens, drawn.output_tokens) == (
        "openai",
        True,
        1120,
        10,
    )
    path_, _, body = provider.requests[-1]
    assert path_ == "/v1/images/generations" and body["n"] == 1 and body["size"] == "1024x1024"
    assert "2 checked, 0 differ" in recompute()


def test_without_a_breakdown_all_output_is_priced_as_image(provider, painter, deliver):
    client, product, content = a_post()
    usage = {"total_input_tokens": 100, "total_output_tokens": 1200}
    provider.queue(answer(idea()))
    painter.queue(GEMINI.image(PICTURE, usage=usage))

    propose(client, product, content, deliver)

    drawn = UsageRecord.objects.get(alias=Alias.IMAGE)
    assert (drawn.image_tokens, drawn.output_tokens) == (1200, 0)


@pytest.mark.parametrize("usage", [None, {}], ids=["with-usage", "without-usage"])
def test_a_model_billed_by_the_picture(provider, painter, deliver, usage):
    client, product, content = a_post()
    AIModel.objects.filter(image_output="yes").update(
        image_output_price=None,
        image_max_tokens=None,
        price_per_image="0.040000",
        input_price=0,
        output_price=0,
    )
    provider.queue(answer(idea()))
    painter.queue(GEMINI.image(PICTURE, usage=usage))

    propose(client, product, content, deliver)

    drawn = UsageRecord.objects.get(alias=Alias.IMAGE)
    assert (drawn.cost, drawn.per_image_rate, drawn.images, drawn.status) == (
        Decimal("0.04"),
        Decimal("0.04"),
        1,
        "recorded",
    )
    assert "2 checked, 0 differ" in recompute()


def test_a_timeout_after_sending_is_charged_as_a_whole_picture(
    provider, painter, deliver, monkeypatch
):
    client, product, content = a_post()
    monkeypatch.setattr(transport, "READ_TIMEOUT", 0.3)
    provider.queue(answer(idea()))
    late = GEMINI.image(PICTURE)
    late.delay = 1.5
    painter.queue(late)

    propose(client, product, content, deliver)

    drawn = UsageRecord.objects.get(alias=Alias.IMAGE)
    assert (drawn.status, drawn.images, drawn.image_tokens) == ("estimated", 1, 1120)
    assert drawn.cost >= Decimal("0.0336")
    assert AgentRun.objects.get().error_code == "ai_unavailable"
    assert "2 checked, 0 differ" in recompute()


def test_the_most_it_can_cost_is_reserved(provider, painter, deliver, monkeypatch):
    client, product, content = a_post()
    held = []
    handled = draw_image.ai.generate_image

    def watched(call, prompt):
        real = router.adapter_for

        def adapter(credential):
            built = real(credential)
            made = built.image

            def image(request):
                held.append((UsageReservation.objects.get().amount, request, prompt))
                return made(request)

            built.image = image
            return built

        with monkeypatch.context() as patch:
            patch.setattr(router, "adapter_for", adapter)
            return handled(call, prompt)

    monkeypatch.setattr(draw_image.ai, "generate_image", watched)
    provider.queue(answer(idea()))
    painter.queue(GEMINI.image(PICTURE))

    propose(client, product, content, deliver)

    [(amount, request, prompt)] = held
    # Worked out here, not by the code under test: the whole prompt as input, every output
    # token allowed, and the picture on top.
    tokens = len(prompt.encode()) + 2000
    most = (tokens * Decimal("1.5") + 4096 * Decimal("7.5") + 1120 * 30) / 1_000_000
    assert request.max_output_tokens == 4096 and abs(amount - most) <= Decimal("0.00000001")


def test_with_too_little_budget_nothing_is_drawn(provider, painter, deliver):
    client, product, content = a_post()
    Budget.objects.update_or_create(
        workspace=product.workspace, defaults={"monthly_limit": Decimal("0.05")}
    )
    AIModel.objects.filter(image_output="yes").update(image_max_tokens=100_000)
    provider.queue(answer(idea()))

    proposal = propose(client, product, content, deliver)

    assert proposal["status"] == "failed" and painter.requests == []
    assert AgentRun.objects.get().error_code == "ai_budget_exceeded"


def test_one_run_at_a_time(provider, painter):
    client, product, content = a_post()
    first = client.post(path(product, content, "/image-proposals"), {"version": 1})
    second = client.post(path(product, content, "/image-proposals"), {"version": 1})

    assert first.status_code == 202
    assert_error(second, 409, "run_in_progress")
    assert ContentImageProposal.objects.count() == 1


def test_a_pause_between_the_stages_draws_nothing(provider, painter, deliver, monkeypatch):
    client, product, content = a_post()
    asked = draw_image._ask

    def then_pause(*args, **kwargs):
        result = asked(*args, **kwargs)
        assert client.post(url(product, "/agent/pause")).status_code == 200
        return result

    monkeypatch.setattr(draw_image, "_ask", then_pause)
    provider.queue(answer(idea()))

    proposal = propose(client, product, content, deliver)

    assert proposal["status"] == "failed" and painter.requests == []
    assert AgentRun.objects.get().status == "cancelled"
    again = client.post(path(product, content, "/image-proposals"), {"version": 1})
    assert_error(again, 409, "agent_paused")


def test_a_failed_drawing_can_be_retried_without_asking_for_the_idea_again(
    provider, painter, deliver
):
    client, product, content = a_post()
    provider.queue(answer(idea()))
    painter.queue(GEMINI.error(503), GEMINI.image(PICTURE))
    proposal = propose(client, product, content, deliver)
    run = AgentRun.objects.get()

    retry(client, run.pk, deliver)

    shown = client.get(path(product, content, f"/image-proposals/{proposal['id']}")).json()
    assert shown["status"] == "ready" and len(provider.requests) == 1
    assert get_run(client, run.pk)["status"] == "completed"


def test_a_post_without_text_and_a_workspace_without_an_image_model(provider, deliver):
    client, product, content = a_post(body="")
    asked = client.post(path(product, content, "/image-proposals"), {"version": 1})
    assert_error(asked, 409, "content_empty")

    client.post(path(product, content, "/versions"), {"version": 1, "body": "Now there is text"})
    asked = client.post(path(product, content, "/image-proposals"), {"version": 2})

    assert_error(asked, 503, "ai_not_configured")
    assert provider.requests == [] and not ContentImageProposal.objects.exists()


def test_text_never_goes_to_an_image_model_nor_pictures_to_a_text_model(provider):
    text = AIModel.objects.get()
    picture = image_model()
    # Even routed by mistake.
    ModelRoute.objects.create(alias=Alias.IMAGE, model=text, position=1)
    ModelRoute.objects.create(alias=Alias.FAST, model=picture, position=1)

    assert router.candidates(Alias.IMAGE, "image", Job.IMAGE) == [picture]
    assert router.candidates(Alias.FAST, "structured_output", Job.CHECKING) == [text]
    for alias, model in ((Alias.IMAGE, text), (Alias.REASONING, picture)):
        with pytest.raises(ValidationError):
            ModelRoute(alias=alias, model=model, position=7).full_clean()


@pytest.mark.parametrize("adapter", ["anthropic", "openai_compatible"])
def test_adapters_that_make_no_pictures(db, adapter, settings):
    credential = ai_fake.make_credential(adapter, "https://llm.example.com/v1")
    ai_fake.route(
        ai_fake.make_model(
            credential, image_output="yes", image_output_price="1", image_max_tokens=1
        ),
        aliases=[Alias.IMAGE],
    )

    with pytest.raises(AINotConfigured):
        router.Failover(Alias.IMAGE, "image", Job.IMAGE)
    built = router.adapters.build(adapter, api_key="k", base_url="http://127.0.0.1:9/v1")
    with pytest.raises(BadRequest):
        built.image(None)


def test_only_the_image_alias_draws(db):
    call = ai.Call(make_workspace(make_user()), Alias.FAST, "chat", job=Job.IMAGE)
    with pytest.raises(ValueError):
        ai.generate_image(call, "x")


@pytest.mark.parametrize(
    "prices",
    [
        {"image_output_price": None},
        {"image_max_tokens": None},
        {"price_per_image": "0.1"},
    ],
    ids=["no-price", "no-bound", "both-ways"],
)
def test_an_image_model_is_enabled_only_with_one_full_price(db, prices):
    from django.db import IntegrityError

    with pytest.raises(IntegrityError):
        image_model(**prices)


@pytest.mark.parametrize("works", [True, False])
def test_a_check_makes_one_picture_and_records_it(painter, works):
    credential = ProviderCredential.objects.get(adapter="gemini")
    painter.queue(GEMINI.image(PICTURE) if works else GEMINI.image(b"<html></html>"))

    check.run(credential)

    credential.refresh_from_db()
    codes = credential.check_result["models"]["gemini-nano-banana-3"]
    assert (codes["image_output"] == "ok") is works
    assert credential.check_status == ("ok" if works else "failed")
    record = PlatformRecord.objects.get()
    assert (record.images, record.cost, len(painter.requests)) == (1, COST, 1)
    assert AIModel.objects.get(credential=credential).image_output == "yes"
    assert "1 checked, 0 differ" in recompute()


@pytest.mark.django_db(transaction=True)
def test_two_people_asking_at_the_same_moment_start_one_run(provider, painter):
    client, product, content = a_post()
    owner = product.workspace.memberships.get().user
    gate, outcomes = Barrier(2), []

    def ask():
        try:
            gate.wait(timeout=10)
            proposals.propose(owner, product.pk, content.pk, version=1)
            outcomes.append("ok")
        except APIError as error:
            outcomes.append(error.code)
        finally:
            connection.close()

    with patch.object(tasks.execute_run, "delay"):
        threads = [Thread(target=ask) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

    assert sorted(outcomes) == ["ok", "run_in_progress"]
    assert AgentRun.objects.count() == ContentImageProposal.objects.count() == 1


def test_a_picture_is_found_only_through_its_own_post(provider, painter, deliver):
    client, product, content = a_post()
    provider.queue(answer(idea()))
    painter.queue(GEMINI.image(PICTURE))
    proposal = propose(client, product, content, deliver)
    other = client.post(url(product, "/content"), {"title": "Other", "body": "Text"}).json()

    wrong = url(product, f"/content/{other['id']}/image-proposals/{proposal['id']}")

    assert client.get(wrong).status_code == 404
    assert client.get(f"{wrong}/image").status_code == 404
    assert client.post(f"{wrong}/accept", {"version": 1}).status_code == 404
    assert client.post(f"{wrong}/dismiss").status_code == 404
    assert ContentImageProposal.objects.get().status == "ready"


def test_a_picture_dismissed_while_it_is_made_is_not_drawn(provider, painter, deliver, monkeypatch):
    client, product, content = a_post()
    asked = draw_image._ask

    def then_dismiss(*args, **kwargs):
        result = asked(*args, **kwargs)
        proposal = ContentImageProposal.objects.get()
        one = path(product, content, f"/image-proposals/{proposal.pk}")
        assert client.post(f"{one}/dismiss").status_code == 200
        return result

    monkeypatch.setattr(draw_image, "_ask", then_dismiss)
    provider.queue(answer(idea()))

    proposal = propose(client, product, content, deliver)

    assert proposal["status"] == "dismissed" and painter.requests == []
    assert not ContentImage.objects.exists()
