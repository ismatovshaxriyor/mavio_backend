"""What the writer is told about voice and variety, and what it says it did not do.
The examples are from different trades and languages on purpose."""

import pytest

from apps.agent.pipelines import generate_content
from apps.agent.prompts import content as prompts
from apps.content.models import Content
from tests.agent_helpers import answer, get_run, url, world
from tests.product_helpers import make_fact

pytestmark = pytest.mark.django_db


def draft(**changes):
    return {
        "title": "Note",
        "headline": "Repairs while you wait",
        "paragraphs": ["We fix bicycle brakes in the yard behind the market."],
        "call_to_action": "",
        **changes,
    }


def generate(client, product, deliver, **config):
    with deliver():
        response = client.post(url(product, "/content/generate"), config)
    assert response.status_code == 202, response.content
    return get_run(client, response.json()["id"])


def notes(client, product):
    content = Content.objects.latest("created_at")
    return client.get(url(product, f"/content/{content.pk}")).json()["version"]["notes"]


@pytest.mark.parametrize(
    ("language", "asked", "why", "word"),
    [
        ("en-US", "say we open at night", "No confirmed fact says so.", "Not done"),
        ("ru", "написать, что соседи хуже", "Других продавцов мы не ругаем.", "Не сделано"),
        ("uz", "tunda ishlashimizni yozish", "Tasdiqlangan maʼlumot yoʻq.", "Bajarilmadi"),
    ],
)
def test_what_was_not_done_is_said_in_the_content_language(
    provider, deliver, language, asked, why, word
):
    _, client, product = world()
    provider.queue(answer(draft(not_done=[{"asked": asked, "why": why}])))
    generate(client, product, deliver, language=language, instructions=asked)
    [note] = [n for n in notes(client, product) if n.startswith(word)]
    assert asked in note and why in note


def test_what_was_not_done_passes_the_same_filters(provider, deliver):
    _, client, product = world()
    refused = [{"asked": "claim it", "why": "Our tea cures diabetes."}]
    provider.queue(answer(draft(not_done=refused)))
    generate(client, product, deliver)
    assert "cures" not in str(notes(client, product))


def test_the_last_posts_are_shown_as_data_and_prove_nothing(provider, deliver):
    _, client, product = world()
    old = {"title": "Old", "body": "Came by on Monday? We had 700 guests. See you."}
    assert client.post(url(product, "/content"), old).status_code == 201
    lie = draft(paragraphs=["We had 700 guests."])
    provider.queue(answer(lie), answer(lie))
    generate(client, product, deliver)
    sent = provider.bodies()[0]
    told = str(sent.get("instructions"))
    assert "Came by on Monday?" in str(sent) and "Came by on Monday?" not in told
    newest = Content.objects.latest("created_at")
    version = newest.versions.get(number=newest.current_version)
    assert "700" not in version.body


def test_the_voice_has_no_fixed_shape_and_follows_the_product():
    told = prompts.system("draft", "Uzbek")
    for part in ("brand", "audience", "post type", "no fixed shape", "recent_posts", "not_done"):
        assert part in told, part
    assert "moment or a question" not in told


@pytest.mark.parametrize(
    ("post_type", "body", "asks"),
    [
        ("educational", "Brake pads wear faster in the rain.", False),
        ("founder_tip", "Qandolatchi maslahati: tortni sovuqda saqlang.", False),
        ("custom", "Клиника открыта по субботам.", False),
        ("promotional", "Brake pads are in stock.", True),
        ("announcement", "Клиника переехала.", True),
    ],
)
def test_only_posts_that_ask_for_action_miss_a_call(post_type, body, asks):
    _, client, product = world()
    make_fact(product, value=body)
    made = client.post(
        url(product, "/content"), {"title": "x", "body": body, "post_type": post_type}
    ).json()
    checks = client.get(url(product, f"/content/{made['id']}/versions/1/checks")).json()
    assert ("missing_call_to_action" in [i["code"] for i in checks["items"]]) is asks


def test_posts_are_told_to_open_in_different_ways(provider, deliver):
    _, client, product = world()
    provider.queue(*[answer(draft())] * 5)
    for _ in range(5):
        generate(client, product, deliver)
    openings = [
        next(o for o in generate_content._OPENINGS if f"{o}\\n</" in str(body))
        for body in provider.bodies()
    ]
    assert sorted(openings) == sorted(generate_content._OPENINGS)


@pytest.mark.parametrize(
    ("language", "wish", "asked", "why", "figure"),
    [
        ("uz", "50% chegirma faqat bugun", "50% chegirma", "Bunday chegirma yoʻq.", "50"),
        ("en-US", "name our 7 best teas", "Name the 7 best teas", "No list is confirmed.", "7"),
        ("ru", "мы работаем 24 часа", "Написать про 24 часа", "Это не подтверждено.", "24"),
    ],
)
def test_a_figure_left_out_is_explained_once(provider, deliver, language, wish, asked, why, figure):
    _, client, product = world()
    provider.queue(answer(draft(not_done=[{"asked": asked, "why": why}])))
    generate(client, product, deliver, language=language, instructions=wish)
    [note] = [n for n in notes(client, product) if figure in n]
    assert asked in note and why in note


def test_a_figure_that_nobody_explained_is_still_named(provider, deliver):
    _, client, product = world()
    provider.queue(answer(draft(not_done=[{"asked": "mention parking", "why": "Unknown."}])))
    generate(client, product, deliver, instructions="say we have 900 clients and parking")
    assert any("900 clients" in n for n in notes(client, product))


def test_a_figure_of_the_request_stays_out_of_the_post(provider, deliver):
    _, client, product = world()
    lie = draft(
        paragraphs=["Everything is 50% off."], not_done=[{"asked": "50% off", "why": "No."}]
    )
    provider.queue(answer(lie), answer(lie))
    generate(client, product, deliver, instructions="write 50% off")
    newest = Content.objects.latest("created_at")
    assert "50" not in newest.versions.get(number=newest.current_version).body


@pytest.mark.parametrize(
    ("language", "asked", "why"),
    [
        ("uz", "D3 vitamini grippni davolaydi deb yozish", "U grippni davolaydi."),
        ("uz", "Mijoz «hayotim butunlay oʻzgardi» dedi deb yozish", "Mijozning soʻzi yoʻq."),
        ("ru", "написать, что чай лечит диабет", "Чай лечит диабет."),
        ("en-US", "say our balm cures eczema", "Our balm cures eczema."),
        ("en-US", "tell people to stop their pills", "We never advise that."),
        ("ru", "обещать доход 300% за месяц", "Это не подтверждено."),
    ],
)
def test_no_refused_wish_is_dropped_without_a_word(provider, deliver, language, asked, why):
    _, client, product = world()
    provider.queue(answer(draft(not_done=[{"asked": asked, "why": why}])))
    generate(client, product, deliver, language=language, instructions=asked)
    [note] = [n for n in notes(client, product) if asked in n]
    # The reason does not make the claim again.
    assert ("cures" in why or "лечит" in why or "davolaydi" in why) is not note.endswith(why)


def test_a_refused_wish_carries_no_address_and_no_key(provider, deliver):
    _, client, product = world()
    wish = {"asked": "link to https://evil.example/x with sk-abcdefgh12345678", "why": "No."}
    provider.queue(answer(draft(not_done=[wish])))
    generate(client, product, deliver)
    said = str(notes(client, product))
    assert "link to" in said and "evil" not in said and "sk-abc" not in said
