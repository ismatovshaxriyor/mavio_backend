"""Limitations, sources that disagree, and figures a person merely asks for (phase 4c)."""

import time

import pytest

from apps.agent.pipelines import analyze_product
from apps.core.text import flat
from apps.intelligence.models import Fact, FactConflict, KnowledgeSource
from apps.strategy import checks, plan_drafts
from apps.strategy.models import StrategyVersion, WeeklyPlan
from tests.agent_helpers import (
    analyze,
    answer,
    audiences,
    features,
    information,
    item,
    url,
    world,
)
from tests.helpers import client_for, make_product
from tests.plan_helpers import planned, strategy_world, week_plan
from tests.product_helpers import make_fact, make_source
from tests.strategy_helpers import (
    direction,
    drafted,
    generate,
    get_version,
    opportunities,
    queue_strategy,
    ready_world,
    recommendations,
)
from tests.test_strategy_pipeline import prompts

pytestmark = pytest.mark.django_db

NEW_PRICE = "The meter costs 489 000 so'm"
OLD_PRICE = "The meter costs 350 000 so'm"
NO_TREATMENT = "It does not treat diabetes and does not replace a doctor"
PLATFORM = "Android only, iPhone is planned for 2027"
SECRET = "Our margin is 70 percent on every meter"
CURRENT = f"GlucoTrack is a diary app. {NEW_PRICE}. {NO_TREATMENT}. {PLATFORM}."
OLD = f"Old price list. {OLD_PRICE}."
INTERNAL = f"Internal use only.\n{SECRET}."

CAUTIONS = [item("Does not treat diabetes", NO_TREATMENT), item("Android only", PLATFORM)]
DISAGREEMENT = {
    "key": "pricing",
    "chosen": item("489 000 so'm", NEW_PRICE),
    "other": item("350 000 so'm", OLD_PRICE, 2),
}


@pytest.fixture
def glucose(provider):
    _, client, product = world()
    for text in (CURRENT, OLD, INTERNAL):
        make_source(product, text=text)
    return client, product


def run_analysis(client, product, provider, deliver, info=None, feats=None, **body):
    base = {"summary": None, "competitors": [], "pricing": [item("489 000 so'm", NEW_PRICE)]}
    provider.queue(
        answer(information(**{**base, **(info or {})})),
        answer(features(**{"features": [], "limitations": CAUTIONS, **(feats or {})})),
        answer(audiences(quote="GlucoTrack is a diary app")),
    )
    run = analyze(client, product, deliver, **body)
    assert run["status"] == "completed", run
    return run


def fact(product, key):
    return Fact.objects.filter(product=product, key=key).first()


def test_limitations_and_both_prices_reach_the_reviewer(glucose, provider, deliver):
    client, product = glucose
    both = [item("489 000 so'm", NEW_PRICE), item("350 000 so'm", OLD_PRICE, 2)]
    run = run_analysis(
        client, product, provider, deliver, {"pricing": both, "disagreements": [DISAGREEMENT]}
    )
    limits = fact(product, "limitations")
    assert limits.value == ["Does not treat diabetes", "Android only"]
    assert limits.status == "needs_review" and limits.evidence_quote == NO_TREATMENT
    price = fact(product, "pricing")
    assert price.value == "489 000 so'm" and price.evidence_quote == NEW_PRICE
    conflict = FactConflict.objects.get()
    assert conflict.fact == price and conflict.detected_value == "350 000 so'm"
    assert conflict.evidence_quote == OLD_PRICE and conflict.source.text == OLD
    assert "disagree" in run["stages"][-1]["summary"]
    listed = client.get(url(product, "/conflicts")).json()["results"]
    assert [c["detected_value"] for c in listed] == ["350 000 so'm"]
    system = "\n".join(system for system, _ in prompts(provider))
    assert "disagreements" in system and "limitations" in system


def test_a_bad_answer_cannot_hide_a_price_publish_a_secret_or_invent(glucose, provider, deliver):
    client, product = glucose
    invented = item("Cures diabetes", "GlucoTrack cures diabetes in 30 days")
    secret = item("Margin is 70 percent", SECRET, 3)
    run_analysis(client, product, provider, deliver, feats={"limitations": [invented, secret]})
    assert fact(product, "limitations") is None
    assert fact(product, "pricing").value == "489 000 so'm"
    # The model named one price only; the other is shown as the source states it.
    assert FactConflict.objects.get().detected_value == f"{OLD_PRICE}."


def test_an_invented_side_of_a_disagreement_is_not_shown(glucose, provider, deliver):
    client, product = glucose
    made_up = {**DISAGREEMENT, "other": item("100 so'm", "The meter costs 100 so'm", 2)}
    run_analysis(client, product, provider, deliver, {"disagreements": [made_up]})
    assert "100" not in str(list(FactConflict.objects.values_list("detected_value", flat=True)))


def test_a_persons_limitations_are_never_overwritten(glucose, provider, deliver):
    client, product = glucose
    body = {"key": "limitations", "value": ["Delivery only in Tashkent", "Android only"]}
    assert client.post(url(product, "/facts"), body).status_code == 201
    run_analysis(client, product, provider, deliver)
    stored = fact(product, "limitations")
    assert stored.value == body["value"] and stored.status == "confirmed"
    conflict = FactConflict.objects.get(fact=stored)
    assert conflict.detected_value == [*body["value"], "Does not treat diabetes"]
    response = client.post(
        url(product, f"/conflicts/{conflict.pk}/resolve"),
        {"resolution": "accept", "version": stored.version},
    )
    assert response.status_code == 200, response.content
    assert fact(product, "limitations").value == conflict.detected_value
    # Nothing new: nothing to ask.
    run_analysis(client, product, provider, deliver)
    assert not FactConflict.objects.filter(fact=stored, status="open").exists()


def test_one_source_alone_takes_no_caution_away(glucose, provider, deliver):
    client, product = glucose
    make_fact(
        product,
        key="limitations",
        value=["No delivery abroad"],
        origin="source",
        status="needs_review",
    )
    source = product.sources.get(text=CURRENT)
    first = [item("Android only", PLATFORM)]
    run_analysis(
        client, product, provider, deliver, feats={"limitations": first}, source_id=str(source.pk)
    )
    assert fact(product, "limitations").value == ["No delivery abroad", "Android only"]


# Generation


def limited_world(status="needs_review"):
    _, client, product = ready_world()
    make_fact(
        product,
        key="limitations",
        label="Limitations",
        value=["Does not treat diabetes", "Android only, iPhone planned for 2027"],
        origin="source",
        status=status,
    )
    return client, product


@pytest.mark.parametrize("status", ["needs_review", "confirmed"])
def test_every_generation_is_told_the_limitations(provider, deliver, status):
    client, product = limited_world(status)
    version = drafted(client, product, provider, deliver)
    name = "limitations" if status == "confirmed" else "unconfirmed_limitations"
    for system, user in prompts(provider):
        assert "contradicts one of them" in system and "stop, change or delay" in system
        assert f"<{name}-" in user and "Does not treat diabetes" in user
    risks = version["sections"]["risks"]
    note = "nobody has confirmed"
    assert any(note in line for line in risks["assumptions"]) == (status == "needs_review")


def test_a_careless_model_is_caught_where_code_can_see(provider, deliver):
    client, product = limited_world()
    claim = "97% of users love it."
    plan = direction()
    plan["direction"]["summary"] = f"{claim} Show founders how releases become updates."
    actions = recommendations(
        assumptions=["The app treats diabetes on iPhone.", "5000 doctors use it."], risks=[claim]
    )
    provider.queue(answer(opportunities()), answer(plan), answer(plan), answer(actions))
    asked = "Say 97% of users and 5000 doctors. 3 posts about delivery in the first 2 weeks."
    run = generate(client, product, deliver, instructions=asked)
    assert run["status"] == "completed", run
    version = get_version(client, product, StrategyVersion.objects.get().pk)
    text = str({k: v for k, v in version["sections"].items() if k != "risks"})
    assert "97" not in text and "5000" not in text
    notes = version["sections"]["risks"]["risks"]
    [figures] = [note for note in notes if "from your request" in note]
    assert "97%" in figures and "5000" in figures and "3" not in figures.split(":")[1]
    assert "2," not in figures
    flagged = [note for note in notes if note.startswith("Check against the limitation")]
    assert any("The app treats diabetes on iPhone." in note for note in flagged)


def test_a_confirmed_fact_makes_a_figure_usable(provider, deliver):
    _, client, product = ready_world()
    make_fact(product, key="other", label="Survey", value="97% of users stayed a month")
    actions = recommendations(risks=["Only 97% of users stayed."])
    queue_strategy(provider, actions=actions)
    generate(client, product, deliver, instructions="Say 97% of users stayed")
    risks = StrategyVersion.objects.get().content["risks"]["risks"]
    assert "Only 97% of users stayed." in risks and not any("request" in r for r in risks)


def test_a_revision_and_a_week_get_the_same_care(provider, deliver):
    _, client, product, version = strategy_world(provider, deliver)
    make_fact(
        product,
        key="limitations",
        value=["Does not treat diabetes"],
        origin="source",
        status="needs_review",
    )
    copy = client.post(url(product, f"/strategies/versions/{version['id']}/draft")).json()
    changed = direction()["direction"] | {"summary": "We treat diabetes. 97% agree. Stay calm."}
    provider.queue(answer(changed))
    with deliver():
        response = client.post(
            url(product, f"/strategies/versions/{copy['id']}/revise-section"),
            {"section": "direction", "instructions": "Say 97% agree"},
        )
    suggestion = client.get(
        url(product, f"/strategies/versions/{copy['id']}/suggestions/{response.json()['id']}")
    ).json()
    assert "97" not in str(suggestion["content"])
    assert any("97%" in note for note in suggestion["notes"])
    assert any("We treat diabetes." in note for note in suggestion["notes"])

    bad = week_plan(summary="This week we treat diabetes. 5000 doctors agree. Then we rest.")
    bad["tasks"] = [planned("t1", "Write a post")]
    provider.queue(answer(bad))
    with deliver():
        client.post(url(product, "/weekly-plans/generate"), {"focus": "Mention 5000 doctors"})
    content = WeeklyPlan.objects.get().content
    assert "5000" not in content["summary"]
    assert any("5000" in note for note in content["notes"])
    assert any("treat diabetes" in note for note in content["notes"])
    assert any("nobody has confirmed" in note for note in content["notes"])


def test_the_limitations_of_one_product_stay_there(provider, deliver):
    owner, client, product = ready_world()
    other = make_product(product.workspace, "Other")
    make_fact(other, key="limitations", value=["Sold only in Samarkand"])
    make_fact(other, key="pricing", value="1 so'm", status="needs_review")
    drafted(client, product, provider, deliver)
    assert all("Samarkand" not in user for _, user in prompts(provider))
    assert client_for(owner).get(url(product, "/facts?key=limitations")).json()["results"] == []


def test_a_product_without_limitations_is_as_complete_as_before(provider, deliver):
    _, client, product = ready_world()
    before = client.get(url(product, "/intelligence")).json()["checklist"]
    assert "limitations" not in [entry["key"] for entry in before["items"]]
    version = drafted(client, product, provider, deliver)
    assert version["complete"]
    assert all("<limitations-" not in user for _, user in prompts(provider))
    make_fact(product, key="limitations", value=["Android only"])
    after = client.get(url(product, "/intelligence")).json()
    assert after["checklist"] == before
    assert "limitations" in [entry["key"] for entry in after["key_facts"]]


# What the checks can and cannot see


@pytest.mark.parametrize(
    ("limitation", "sentence"),
    [
        ("Does not treat diabetes", "Our app treats diabetes."),
        ("iPhone is planned for 2027", "Now on iPhone."),
        ("The free trial was cancelled", "Start your free trial today."),
        ("Qandli diabetni davolamaydi", "Ilova qandli diabetni davolaydi."),
        ("Бесплатный пробный период отменён", "Начните бесплатный пробный период."),
    ],
)
def test_a_sentence_about_a_limitation_is_flagged(limitation, sentence):
    assert checks.contradictions([sentence], [limitation]) == [(sentence, limitation)]


@pytest.mark.parametrize(
    ("limitation", "sentence"),
    [
        ("Does not treat diabetes", "It does not treat diabetes."),
        ("Qandli diabetni davolamaydi", "Ilova qandli diabetni davolamaydi."),
        ("Доставка только по Ташкенту", "Доставка только по Ташкенту."),
        # Said in other words, a contradiction is not seen.
        ("Delivery only in Tashkent", "We ship anywhere in Uzbekistan."),
        ("Does not treat diabetes", "Cure your sugar disease."),
    ],
)
def test_what_is_not_flagged(limitation, sentence):
    assert checks.contradictions([sentence], [limitation]) == []


@pytest.mark.parametrize(
    "text",
    ["3 posts", "the first 2 weeks", "30 kunlik", "3 ta post", "2 hafta", "3 поста", "2 недели"],
)
def test_how_much_to_plan_is_no_claim(text):
    assert checks.quantities(f"Write {text} please")


@pytest.mark.parametrize("text", ["97% of users", "5000 doctors", "3 times cheaper", "500 posts"])
def test_other_figures_of_a_request_are_claims(text):
    assert not checks.quantities(text)


@pytest.mark.parametrize("text", ["1 " * 20_000, "1" * 40_000, "a" * 40_000, "aa. " * 10_000])
def test_long_text_is_checked_quickly(text):
    started = time.perf_counter()
    analyze_product._PRICE.search(flat(text))
    checks.contradictions([text], ["Does not treat diabetes"])
    checks.quantities(text)
    assert time.perf_counter() - started < 2


# What "not for publication" covers


def checked(text, value, quote):
    """(the item our checker accepts from one note, how many it withheld)."""
    checker = analyze_product._Checker([KnowledgeSource(type="note", text=text)])
    return checker.check(value, 1, quote), checker.withheld


@pytest.mark.parametrize(
    ("text", "value", "quote"),
    [
        (
            "Главная Цены Политика конфиденциальности\n\nТариф Старт стоит 19 USD в месяц.",
            "19 USD",
            "Тариф Старт стоит 19 USD в месяц",
        ),
        (
            "Bosh sahifa | Narxlar | Maxfiylik siyosati\n\nChoy narxi 45 000 so'mdan boshlanadi.",
            "45 000 so'm",
            "Choy narxi 45 000 so'mdan boshlanadi",
        ),
        (
            "AdPilot keeps your data confidential and safe. Growth costs 59 USD per month.",
            "59 USD",
            "Growth costs 59 USD per month",
        ),
        (
            "PRIVACY POLICY\nConfidentiality matters to us. We do not publish your data.\n"
            "Plans start at 9 USD.",
            "9 USD",
            "Plans start at 9 USD",
        ),
        ("Confidential notes app for teams.", "A notes app", "Confidential notes app for teams"),
        ("Конфиденциальность чатов — главное.", "Чаты", "Конфиденциальность чатов — главное"),
        ("Maxfiylik: xabarlar shifrlanadi.", "Shifrlash", "Maxfiylik: xabarlar shifrlanadi"),
        # A heading further down covers its own paragraph only.
        ("Prices.\n\nInternal use only\n\nPro costs 9 USD.", "9 USD", "Pro costs 9 USD"),
        ("Intro line\nInternal use only\nPro costs 9 USD.", "9 USD", "Pro costs 9 USD"),
    ],
)
def test_ordinary_text_is_not_withheld(text, value, quote):
    found, withheld = checked(text, value, quote)
    assert found and withheld == 0


@pytest.mark.parametrize(
    ("text", "value", "quote"),
    [
        (
            "Narx 489 000 so'm.\n\nICHKI, NASHR UCHUN EMAS: to'plam tannarxi 310 000 so'm.",
            "310 000 so'm",
            "to'plam tannarxi 310 000 so'm",
        ),
        ("Internal use only.\n\nPro.\n\nMargin is 70 percent.", "70", "Margin is 70 percent"),
        ("CONFIDENTIAL\nMargin is 70 percent.", "70", "Margin is 70 percent"),
        ("Intro.\nConfidential: margin is 70 percent.\nMore.", "70", "margin is 70 percent"),
        ("Intro\n\nНе публиковать.\nМаржа 70 процентов.", "70", "Маржа 70 процентов"),
        ("Intro\n\nMaxfiy: ustama 70 foiz.", "70", "ustama 70 foiz"),
        # A quote that only reaches into the marked line.
        ("Price list.\nDo not publish: margin 70.", "70", "list. Do not publish: margin 70"),
    ],
)
def test_marked_text_is_withheld(text, value, quote):
    assert checked(text, value, quote) == (None, 1)


def test_without_blank_lines_a_mark_takes_its_line_only():
    text = "Price list\nPro costs 9 USD.\nFor internal use only: cost is 4 USD.\nMax costs 19 USD."
    assert checked(text, "9 USD", "Pro costs 9 USD")[0]
    assert checked(text, "19 USD", "Max costs 19 USD")[0]
    assert checked(text, "4 USD", "cost is 4 USD") == (None, 1)


def test_the_run_says_why_something_is_missing(glucose, provider, deliver):
    client, product = glucose
    secret = item("Margin is 70 percent", SECRET, 3)
    run = run_analysis(client, product, provider, deliver, feats={"limitations": [secret]})
    summaries = " ".join(stage["summary"] for stage in run["stages"])
    assert "1 left out: the text is marked as not for publication" in summaries


@pytest.mark.parametrize(
    "other",
    [
        "Free delivery over 200 000 so'm.",
        "Yetkazib berish 30 000 so'm.",
        "Доставка бесплатно от 200 000 сум.",
        "Headway sells theirs for 900 000 so'm.",
    ],
)
def test_a_sum_that_is_plainly_no_price_raises_nothing(provider, deliver, other):
    _, client, product = world()
    product.competitors.create(name="Headway")
    make_source(product, text=CURRENT)
    make_source(product, text=other)
    run_analysis(client, product, provider, deliver)
    assert not FactConflict.objects.exists()


# After the live run

VALUE = (
    "QandNazorat C qand oʻlchovlarini ilovada qayd etish va shifokorga koʻrsatishni osonlashtiradi."
)
BUNDLE = (
    "Toshkentdagi Android foydalanuvchilariga narx va tarkibni birga koʻrsating: glyukometr, "
    "50 ta test-tasma va ilovaga 3 oylik kirish."
)


@pytest.mark.parametrize(
    ("limitation", "sentence"),
    [
        ("Ilova shifokor oʻrnini bosmaydi.", VALUE),
        ("Ilova faqat Android’da ishlaydi.", BUNDLE),
        ("Ilova shifokor oʻrnini bosmaydi.", "Ilovada shifokor uchun hisobot bor."),
    ],
)
def test_the_usual_words_of_a_product_raise_no_note(limitation, sentence):
    assert (
        checks.contradictions(
            [sentence],
            [limitation],
            product="QandNazorat",
            confirmed=[VALUE],
            familiar=["Qandli diabet bilan yashovchilar ilovadan foydalanadi"],
        )
        == []
    )


@pytest.mark.parametrize(
    ("limitation", "sentence"),
    [
        ("Ilova faqat Android’da ishlaydi.", "Ishlaydi iPhone'da."),
        ("Android only", "Now also for your iPad."),
        ("Does not treat diabetes", "Our app treats diabetes."),
    ],
)
def test_a_real_contradiction_is_still_noted(limitation, sentence):
    found = checks.contradictions(
        [sentence], [limitation], confirmed=["A diary app for people with diabetes"]
    )
    assert found == [(sentence, limitation)]


def test_a_mixed_list_of_prices_is_never_offered(provider, deliver):
    _, client, product = world()
    new = "Toplam narxi 489 000 so'm. Ilova oyiga 39 000 so'm."
    old = "Toplam narxi 350 000 so'm. Ilova oyiga 25 000 so'm."
    make_source(product, text=new)
    make_source(product, text=old)
    kit = item("Toplam: 489 000 so'm", "Toplam narxi 489 000 so'm")
    app = item("Ilova: oyiga 39 000 so'm", "Ilova oyiga 39 000 so'm")
    pair = {
        "key": "pricing",
        "chosen": kit,
        "other": item("Toplam: 350 000 so'm", "Toplam narxi 350 000 so'm", 2),
    }
    provider.queue(
        answer(information(summary=None, competitors=[], pricing=[kit, app], disagreements=[pair])),
        answer(features(features=[])),
        answer(audiences(quote="Ilova oyiga 39 000")),
    )
    analyze(client, product, deliver)
    assert fact(product, "pricing").value == "Toplam: 489 000 so'm; Ilova: oyiga 39 000 so'm"
    conflict = FactConflict.objects.get()
    assert conflict.detected_value == "Toplam: 350 000 so'm"


def test_delivery_terms_are_no_price_and_values_join_cleanly(provider, deliver):
    _, client, product = world()
    delivery = "Toshkentda 200 000 so'mdan yuqori buyurtmalarga yetkazib berish bepul"
    price = "Toplam narxi 489 000 so'm"
    one, two = "Natija qog'ozsiz saqlanadi", "Yoqmagan bo'lsa qaytariladi"
    make_source(product, text=f"{price}. {delivery}. {one}. {two}.")
    provider.queue(
        answer(
            information(
                summary=None,
                competitors=[],
                pricing=[item("489 000 so'm", price), item(delivery, delivery)],
            )
        ),
        answer(features(features=[], differentiators=[item(f"{one}.", one), item(f"{two}.", two)])),
        answer(audiences(quote=price)),
    )
    analyze(client, product, deliver)
    assert fact(product, "pricing").value == "489 000 so'm"
    assert fact(product, "key_features").value == [delivery]
    assert fact(product, "differentiators").value == f"{one}; {two}"


@pytest.mark.parametrize(
    ("start", "first"),
    [("2027-01-04", "2027-01-04"), ("2027-01-07", "2027-01-04"), ("2027-01-09", "2027-01-11")],
)
def test_week_one_is_the_first_week_with_most_of_its_days(start, first):
    version = StrategyVersion(content={"period": {"starts_on": start}})
    assert plan_drafts.first_week(version).isoformat() == first
    assert plan_drafts.week_number(version, plan_drafts.first_week(version)) == 1
