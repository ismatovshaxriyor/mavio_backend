"""Which written figures count as the same, for the analysis and the strategy."""

import pytest

from apps.core.text import Figures, flat
from apps.strategy.checks import quantities, sentences


@pytest.mark.parametrize(
    ("source", "claim"),
    [
        # Every thousands separator, in both directions.
        ("45 000 so'mdan", "45,000"),
        ("320 000 so'm", "320000 so'm"),
        ("45\u00a0000", "45 000"),
        ("45\u2009000", "45000"),
        ("45\u202f000", "45.000"),
        ("45,000", "45 000"),
        ("45.000", "45,000"),
        ("45'000", "45000"),
        ("45\u2019000", "45 000"),
        ("45000", "45\u00a0000"),
        ("1.234.567", "1234567"),
        ("1,234,567", "1 234 567"),
        ("1 234 567", "1.234.567"),
        ("1,234,567.50 USD", "1234567.5"),
        ("1.234.567,50", "1,234,567.50"),
        ("1 234,5", "1234.5"),
        # Decimals.
        ("4.50 per seat", "4,5"),
        ("4,5", "4.50"),
        ("29.00", "29"),
        ("rating 0,500", "0.5"),
        # Ambiguous: any sensible reading.
        ("1.500", "1500"),
        ("1.500", "1.5"),
        ("1,500", "1.500"),
        ("5 100", "5100"),
        ("5 100", "5"),
        ("5 100", "100"),
        ("5 100", "5 100"),
        # Lists and neighbours.
        ("10 000, 20 000", "10000"),
        ("10 000, 20 000", "20,000 and 10,000"),
        ("2025 100 users", "2025"),
        ("2025 100 users", "100"),
        ("2025 100 users", "2025 100"),
        ("plans 10,20,30", "20"),
        ("since 04.01.2027", "2027"),
        ("version 2.4.1", "2.4.1"),
        ("10 000 20 000", "20000"),
        ("$29 a month", "29"),
        ("5-10 seats", "10"),
        # Number words and suffixes, in both directions.
        ("45 ming so'm", "45,000"),
        ("45 000 so'm", "45 ming"),
        ("2 mln", "2 000 000"),
        ("2000000", "2 million"),
        ("1,5 mln", "1500000"),
        ("1 500 000", "1,5 million"),
        ("3 mlrd", "3 000 000 000"),
        ("3 000 000 000", "3 milliard"),
        ("320k", "320 000"),
        ("320,000", "320K"),
        ("2M users", "2000000"),
        ("2 000 000", "2M"),
        ("1.5 million", "1500000"),
        ("45 thousand", "45000"),
        ("45 тыс. рублей", "45 000"),
        ("2 млн", "2000000"),
        ("3 млрд", "3 000 000 000"),
        ("5 миллионов", "5 mln"),
        ("7 тысяч", "7 ming"),
        ("5 mingta mijoz", "5000"),
        ("45 mingdan", "45,000"),
        ("2 millionga yaqin", "2000000"),
        ("10-20 ming so'm", "10 000"),
        ("10-20 ming so'm", "20,000"),
        ("$5-10k", "5000"),
        ("1 million 200 ming so'm", "1 200 000"),
        ("1 200 000", "1 million 200 ming"),
        ("5 million users", "5 million"),
    ],
)
def test_a_supported_figure(source, claim):
    assert Figures(source).covers(claim)


@pytest.mark.parametrize(
    ("source", "claim"),
    [
        # A part of a grouped number is not a number.
        ("45 000", "45"),
        ("45,000", "45"),
        ("45.000", "45"),
        ("45'000", "45"),
        ("10 000, 20 000", "10"),
        ("10 000, 20 000", "1000020000"),
        ("1,234,567", "234"),
        ("1.000", "1"),
        # Decimals are not whole numbers.
        ("4.50", "450"),
        ("4,5", "45"),
        ("4,5", "4"),
        ("4.5", "4.6"),
        ("1.500", "15"),
        # No reading of the source gives these.
        ("5 100", "510"),
        ("5 100", "51"),
        ("2025 100 users", "2025100"),
        ("5 plans, 100 users", "5 100"),
        ("45\n000", "45000"),
        ("$29", "39"),
        ("10 000", "20 000"),
        ("10 and 20", "10 20 30"),
        ("nothing here", "7"),
        # A multiplied figure does not hold the bare one, and the other way round.
        ("5 million users", "5"),
        ("5 mingta mijoz", "5"),
        ("45 ming", "45"),
        ("320k", "320"),
        ("45 тыс.", "45"),
        ("45", "45 ming"),
        ("2 mln", "2 ming"),
        ("10-20 ming", "10"),
        ("1 million 200 ming", "1000000"),
        ("1 million 200 ming", "200000"),
        # "m" is metres, and other words are no multipliers.
        ("3 m long", "3000000"),
        ("3m long", "3 million"),
        ("3 000 000", "3 m"),
        ("5 km", "5000"),
        ("4 minglab emas, 4 mingyillik", "4000"),
        ("2 Million", "2 billion"),
    ],
)
def test_an_unsupported_figure(source, claim):
    assert not Figures(source).covers(claim)


@pytest.mark.parametrize(
    "text",
    [
        "B2B",
        "v2.4",
        "Week 2",
        "Days 10 and on",
        "Step 3.",
        "1-hafta rejasi",
        "2-kunda",
        "Hafta 3",
        "3-bosqichning",
        "неделя 2",
        "2-я неделя",
        "3-й день",
        "на 2-й неделе",
        "Этап 1.",
    ],
)
def test_names_and_numbering_are_no_figures_for_strategy_only(text):
    assert Figures(skip_names=True).covers(text)
    assert not Figures().covers(text)


@pytest.mark.parametrize(
    "text",
    [
        "2 weeks",
        "Week 100",
        "Week 2 000 users",
        "Month 5,5",
        "30 kunlik reja",
        "2 hafta",
        "5 дней",
        "в день 5 постов",
        "неделя 200",
    ],
)
def test_a_figure_beside_such_words_still_counts(text):
    assert not Figures(skip_names=True).covers(text)


def test_more_can_be_added():
    figures = Figures("10", skip_names=True)
    figures.add("20 000")
    assert figures.covers("20,000 for 10") and not figures.covers("30")


def test_a_long_column_of_figures_is_not_slow():
    figures = Figures(" ".join(["123"] * 20_000))
    assert figures.covers("123") and not figures.covers("124")


@pytest.mark.parametrize(
    "written", ["o\u02bbrganing", "o'rganing", "o\u2018rganing", "o\u2019rganing", "o`rganing"]
)
def test_every_way_of_typing_an_uzbek_letter_is_the_same(written):
    assert flat(written) == "o'rganing"


@pytest.mark.parametrize(
    ("text", "parts"),
    [
        ("Narxi 45 тыс. so'm. Keyin yozing.", ["Narxi 45 тыс. so'm.", "Keyin yozing."]),
        ("Цена 45 тыс. рублей в месяц. Это всё.", ["Цена 45 тыс. рублей в месяц.", "Это всё."]),
        ("Бюджет 2 млн. USD на год.", ["Бюджет 2 млн. USD на год."]),
        ("Их 5 тыс. Это много.", ["Их 5 тыс.", "Это много."]),
        ("Narxi 45 000 so'm. per month.", ["Narxi 45 000 so'm. per month."]),
        ("Users read. 500 teams agree!\nNew line", ["Users read.", "500 teams agree!", "New line"]),
    ],
)
def test_an_abbreviation_does_not_part_a_figure_from_its_unit(text, parts):
    assert sentences(text) == parts


HOLIDAYS = [
    "8 mart yaqin",
    "8-mart bayrami",
    "8 martda ochiqmiz",
    "21 mart — Navroʻz",
    "Скоро 8 марта",
    "8 март муборак",
    "1 сентября в школу",
    "March 8 is close",
    "Dec. 31 is near",
    "31 dekabr kechasi",
]
CLAIMS = [
    "8 martgacha chegirma",
    "только до 8 марта",
    "order by March 8",
    "8 baravar",
    "8% chegirma",
    "7 mart kuni",
    "18 mart kuni",
    "8 marta arzon",
    "March 8% off",
    "1 yanvarda 5 ta sovgʻa",
]


@pytest.mark.parametrize("text", HOLIDAYS)
def test_the_date_of_a_holiday_is_no_claim(text):
    assert Figures(skip_names=True).covers(text)


@pytest.mark.parametrize("text", CLAIMS)
def test_a_deadline_or_another_figure_still_is(text):
    assert not Figures(skip_names=True).covers(text)


def test_a_holiday_in_a_request_does_not_let_its_figure_through():
    allowed = Figures("8 mart yaqin", skip_names=True)
    assert not allowed.covers("Narxlar 8% past")


@pytest.mark.parametrize(
    ("text", "figures"),
    [
        ("smaylik qo'sh, 2-3 ta, ko'p emas", ["2-3"]),
        ("3 ta emoji", ["3"]),
        ("в 2 абзаца", ["2"]),
        ("keep it to 4 sentences", ["4"]),
        ("5 gapdan oshmasin", ["5"]),
        ("3 ta maslahat ber", ["3"]),
        ("дай 5 идей", ["5"]),
        ("give 4 reasons", ["4"]),
        ("50 ta mijoz keldi", []),
        ("emoji bilan yoz, 30% chegirma", []),
        ("smaylik qo'sh, 20 ming so'm", []),
    ],
)
def test_how_the_text_is_to_look_is_no_claim(text, figures):
    assert quantities(text) == figures
