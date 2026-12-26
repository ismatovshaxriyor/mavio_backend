"""Notes as people really type them (tests/fixtures/odam, invented), with a fake model."""

from pathlib import Path

import pytest

from apps.agent.pipelines import analyze_product
from apps.agent.pipelines.generate_strategy import request_notes, verifier
from apps.core.text import Figures
from apps.intelligence.models import Fact, FactConflict, KnowledgeSource
from apps.strategy import checks
from apps.workspaces.models import Workspace
from tests.agent_helpers import analyze, answer, features, information, item, url, world
from tests.product_helpers import make_fact, make_source

NOTES = Path(__file__).parent / "fixtures" / "odam"


def notes(name) -> str:
    return (NOTES / f"{name}.txt").read_text()


def read(provider, deliver, name, pricing=(), features=()):
    """The facts and the run of an analysis of one note, with what the model answers."""
    _, client, product = world()
    make_source(product, text=notes(name))
    provider.queue(
        answer(
            {
                "summary": None,
                "category": None,
                "pricing": list(pricing),
                "competitors": [],
                "disagreements": [],
            }
        ),
        answer(
            {
                "features": list(features),
                "differentiators": [],
                "value_proposition": None,
                "limitations": [],
            }
        ),
        answer({"segments": []}),
    )
    run = analyze(client, product, deliver)
    stages = {stage["name"]: stage for stage in run["stages"]}
    facts = {fact.key: fact.value for fact in Fact.objects.filter(product=product)}
    return facts, stages, run


# 1. Uzbek in Cyrillic


@pytest.mark.parametrize("source", ["ойига 450 минг", "450 мингдан", "450 мингга", "450 мингта"])
@pytest.mark.parametrize("claim", ["450 000 so'm", "450 ming so'm"])
def test_cyrillic_thousands(source, claim):
    assert Figures(source).covers(claim)


@pytest.mark.parametrize(
    ("source", "claim"),
    [
        ("2 миллионга", "2 000 000"),
        ("3 млндан", "3 000 000"),
        ("1 миллиардлик", "1 000 000 000"),
        ("5 миллионов", "5 000 000"),
        ("7 тысяч", "7 000"),
    ],
)
def test_other_multipliers(source, claim):
    assert Figures(source).covers(claim)


@pytest.mark.parametrize("text", ["2-ҳафта", "3-кун", "1-ой", "4-босқичда", "Ҳафта 2"])
def test_cyrillic_plan_parts_are_no_figures(text):
    assert Figures(skip_names=True).uncovered(text) == []


# 2. Number words


@pytest.mark.parametrize(
    ("words", "figure"),
    [
        ("bir yarim million", "1 500 000"),
        ("yarim mln", "500 000"),
        ("ikki yuz ming", "200 000"),
        ("yuz ellik ming", "150 000"),
        ("o'n besh ming", "15 000"),
        ("бир ярим миллион", "1 500 000"),
        ("икки юз минг", "200 000"),
        ("полтора миллиона", "1 500 000"),
        ("двести тысяч", "200 000"),
        ("bir million ikki yuz ming", "1 200 000"),
    ],
)
def test_number_words_before_a_multiplier(words, figure):
    assert Figures(words).covers(figure)


@pytest.mark.parametrize(
    ("words", "figure"),
    [
        ("besh olti ming", "11 000"),
        ("2 yuz ming", "100 000"),
        ("ikki yuz", "200"),
        ("bir necha ming", "1 000"),
        ("ellik", "50"),
        ("har bir mijoz", "1"),
    ],
)
def test_words_never_support_what_they_do_not_say(words, figure):
    assert not Figures(words).covers(figure)


# 3, 4, 5 and 8


def test_shorthand_is_kept_as_written_and_marked(provider, deliver):
    facts, stages, _ = read(
        provider,
        deliver,
        "ovoz",
        pricing=[
            item("Oyiga 450 000 so'm", "йўқ тўхтанг 450 минг бўлди янги йилдан"),
            item("Eski o'quvchilarga 400; bolalarga 300", "эски ўқувчиларга 400 қолади"),
        ],
        features=[
            item("IELTS 8 olgan o'qituvchi", "Ўқитувчимиз IELTS 8 олган"),
            item("Guruhda 8 bola; IELTS 9 olgan", "Гуруҳда 8 та бола"),
            item("Narxi 999 000", "Биринчи дарс бепул"),
        ],
    )
    assert facts["pricing"] == "Oyiga 450 000 so'm; Eski o'quvchilarga 400"
    assert stages["extract_information"]["check_amounts"] == ["pricing"]
    # Of prices the supported part stays, any other text goes whole; what was lost is named.
    assert stages["extract_information"]["left_out"] == ["pricing"]
    assert facts["key_features"] == ["IELTS 8 olgan o'qituvchi"]
    assert stages["identify_features"]["left_out"] == ["key_features"]


def test_the_pricing_fact_carries_the_mark_until_it_is_confirmed(provider, deliver):
    _, client, product = world()
    make_source(product, text=notes("kiyim"))
    kurtka = item("Kurtka: 240", "kurtka 280 000 edi hozi 240 ga tushirdik")
    provider.queue(
        answer(information(summary=None, competitors=[], pricing=[kurtka])),
        answer(features(features=[])),
        answer({"segments": []}),
    )
    analyze(client, product, deliver)

    def pricing():
        listed = client.get(url(product, "/facts")).json()
        return next(f for f in listed.get("results", listed) if f["key"] == "pricing")

    fact = pricing()
    assert fact["check_amounts"] is True
    confirmed = client.post(url(product, f"/facts/{fact['id']}/confirm"), {"version": 1})
    assert confirmed.status_code == 200, confirmed.content
    assert pricing()["check_amounts"] is False


# 4: the model reads the correction; our code keeps the corrected price


def test_a_corrected_price_is_kept_and_the_withdrawn_one_is_not_current(provider, deliver):
    said = "ойига 400 минг, йўқ тўхтанг 450 минг бўлди янги йилдан"
    facts, stages, _ = read(
        provider,
        deliver,
        "ovoz",
        pricing=[item("Oyiga 450 000 so'm", said)],
    )
    assert facts["pricing"] == "Oyiga 450 000 so'm"
    assert "400 000" not in str(facts)
    assert stages["extract_information"]["left_out"] == []
    assert stages["extract_information"]["check_amounts"] == []
    assert not FactConflict.objects.exists()


def test_a_shorthand_amount_is_never_multiplied():
    assert not Figures("hozi 240 ga tushirdik").covers("240 000")


def test_working_hours_survive_and_a_phone_number_does_not(provider, deliver):
    hours = "Ish vaqti 10 dan 8 gacha, yakshanba 5 gacha"
    facts, stages, _ = read(
        provider,
        deliver,
        "kiyim",
        pricing=[
            item("45 000 so'mdan", "narxla 45mingdan boshlanadi"),
            item("Kurtka: 240", "kurtka 280 000 edi hozi 240 ga tushirdik"),
            item("Toshkent ichida yetkazib berish 20 000 so'm", "dastavka toshkent ichida 20ming"),
            item("Telefon: 90 000 00 00", "tel 90 000 00 00 Nilufar"),
        ],
        features=[item(hours, "ish vaqti 10 dan 8 gacha yakshanba 5 gacha")],
    )
    assert facts["pricing"] == "45 000 so'mdan; Kurtka: 240"
    assert hours in facts["key_features"]
    assert "90 000" not in str(facts) and "Nilufar" not in str(facts)
    assert stages["extract_information"]["left_out"] == ["pricing"]


def test_a_price_that_depends_on_a_condition_survives(provider, deliver):
    both = "chiqish 50 ming, moy ozidan bosa ish haqi 80"
    facts, stages, _ = read(
        provider,
        deliver,
        "chat",
        pricing=[
            item("Chiqish 50 ming", both),
            item("Moy mijozniki bo'lsa ish haqi 80", both),
            item(
                "Moy bizdan olinsa ish haqi tekin, chiqish to'lanadi",
                "unda ish haqi tekin faqat chiqish toladi",
            ),
        ],
    )
    assert "Moy mijozniki bo'lsa ish haqi 80" in facts["pricing"]
    assert "ish haqi tekin" in facts["pricing"]
    assert stages["extract_information"]["check_amounts"] == ["pricing"]
    for private in ("Sardor", "Bekzod", "qarz", "2 mln"):
        assert private not in str(facts)


def test_the_model_is_told_what_to_leave_and_what_to_keep(provider, deliver):
    read(provider, deliver, "chat")
    told = str(provider.bodies()[:2])
    for rule in (
        "exactly as the source does",
        "debts",
        "Working hours",
        "under a condition",
        "normal source",
    ):
        assert rule in told


def test_the_digits_of_the_products_own_name_claim_nothing():
    text = "Биз Самарқандда чой сотамиз, келинг"
    checker = analyze_product._Checker([KnowledgeSource(type="note", text=text)], name="Choy 24")
    checker.of("product_summary")
    assert checker.check("Choy 24 choy sotadi", 1, "чой сотамиз")
    assert not checker.check("Choy 24 da 24 xil choy", 1, "чой сотамиз")


# 7


@pytest.mark.django_db
def test_missing_basics_are_named_and_block_nothing():
    _, client, product = world()
    make_source(product, text=notes("kam"))
    ready = client.get(url(product, "/strategies/readiness")).json()
    assert ready["missing_basics"] == [
        "product_summary",
        "value_proposition",
        "key_features",
        "pricing",
    ]
    make_fact(product, key="pricing", label="Pricing", value="50 000 so'm")
    ready = client.get(url(product, "/strategies/readiness")).json()
    assert "pricing" not in ready["missing_basics"]


# 9


def test_a_request_figure_is_shown_with_its_words_and_a_duration_is_not_listed():
    blocks = {
        "instructions": "1 oyda 1000 ta mijoz bosin",
        "focus": "3 ойда IELTS 7 олади",
        "confirmed_facts": "",
    }
    [note] = request_notes(blocks, verifier(blocks), "uz")
    assert "“1000 ta mijoz”" in note and "“IELTS 7 олади”" in note
    assert "oyda" not in note and "ойда" not in note


# Sentences that agree with a limitation, from the live run

NO_EV = "Elektromobillarga hozircha xizmat koʻrsatilmaydi."
NO_ONLINE = "Hozircha onlayn darslar yoʻq."
VARIES = "Natija har kimda har xil boʻladi."
AGREEING = [
    (NO_EV, "Hozircha elektromobillarga xizmat koʻrsatilmasligini aniq yozing."),
    (NO_ONLINE, "Onlayn darslar hozircha mavjud emasligini savol-javob postida aniqlashtiring."),
    (VARIES, "Bu oʻqituvchining shaxsiy natijasi; oʻquvchilarning natijalari turlicha boʻladi."),
    (
        VARIES,
        "Belgilangan muddatda hamma bir xil IELTS natijasiga erishadi degan vaʼdani ishlatmang",
    ),
]


@pytest.mark.parametrize(("limitation", "sentence"), AGREEING)
def test_what_agrees_with_a_limitation_is_not_flagged(limitation, sentence):
    assert checks.contradictions([sentence], [limitation]) == []


# The second live run


def test_a_run_that_finds_nothing_says_so(provider, deliver):
    _, _, run = read(provider, deliver, "chat")
    assert run["status"] == "completed" and run["nothing_found"] is True


def test_a_run_that_finds_something_does_not(provider, deliver):
    _, _, run = read(
        provider, deliver, "chat", pricing=[item("Chiqish 50 ming", "chiqish 50 ming, moy")]
    )
    assert run["nothing_found"] is False


def test_one_text_that_corrects_itself_is_no_conflict_and_nothing_is_said_twice(provider, deliver):
    _, client, product = world()
    make_source(product, text=notes("kiyim"))
    said = "kurtka 280 000 edi hozi 240 ga tushirdik"
    short = item("Kurtka: 240 ga tushirilgan", said)
    full = item("Kurtka: 240 ga tushirilgan (oldingi narxi 280 000 edi)", said)
    other = item("Kiyimlar 45mingdan boshlanadi", "narxla 45mingdan boshlanadi")
    old = item("Kurtka: 280 000", said)
    provider.queue(
        answer(
            information(
                summary=None,
                competitors=[],
                pricing=[short, other, full],
                disagreements=[{"key": "pricing", "chosen": short, "other": old}],
            )
        ),
        answer(features(features=[])),
        answer({"segments": []}),
    )
    analyze(client, product, deliver)
    value = Fact.objects.get(product=product, key="pricing").value
    assert value == f"{other['value']}; {full['value']}"
    assert not FactConflict.objects.exists()


def test_a_latin_summary_of_a_cyrillic_quote_is_accepted(provider, deliver):
    _, client, product = world()
    make_source(product, text=notes("ovoz"))
    summary = item("Ingliz tili kursi", "Хуллас биз инглиз тили курси очганмиз")
    provider.queue(
        answer(information(summary=summary, competitors=[], pricing=[])),
        answer(features(features=[])),
        answer({"segments": []}),
    )
    analyze(client, product, deliver)
    assert Fact.objects.get(product=product, key="product_summary").value == "Ingliz tili kursi"


@pytest.mark.parametrize(
    ("language", "value"),
    [("uz", "Oylik toʻlov 450 ming, Chilonzor"), ("ru", "Oylik toʻlov 450 минг, Чилонзор")],
)
def test_an_uzbek_value_is_written_in_one_script(provider, deliver, language, value):
    _, client, product = world()
    Workspace.objects.filter(pk=product.workspace_id).update(default_language=language)
    make_source(product, text="Ойлик тўлов 450 минг, Чилонзор туманида")
    said = "Ойлик тўлов 450 минг, Чилонзор"
    mixed = item("Oylik toʻlov 450 минг, Чилонзор", said)
    provider.queue(
        answer(information(summary=None, competitors=[], pricing=[mixed])),
        answer(features(features=[])),
        answer({"segments": []}),
    )
    analyze(client, product, deliver)
    fact = Fact.objects.get(product=product, key="pricing")
    assert fact.value == value and fact.evidence_quote == said


@pytest.mark.parametrize(
    ("source", "claim", "covered"),
    [
        ("пн-сб 9-19", "пн–сб 09:00–19:00", True),
        ("open 9:30 to 18", "09:30–18:00", True),
        ("пн-сб 9-19", "пн–сб 09:00–20:00", False),
        ("open at 9", "09:30", False),
    ],
)
def test_the_same_time_of_day_in_another_form(source, claim, covered):
    assert Figures(source).covers(claim) is covered
