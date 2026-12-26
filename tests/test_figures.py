"""Which written figures count as the same, for the analysis and the strategy."""

import pytest

from apps.core.text import Figures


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
    ],
)
def test_an_unsupported_figure(source, claim):
    assert not Figures(source).covers(claim)


@pytest.mark.parametrize("text", ["B2B", "v2.4", "Week 2", "Days 10 and on", "Step 3."])
def test_names_and_numbering_are_no_figures_for_strategy_only(text):
    assert Figures(skip_names=True).covers(text)
    assert not Figures().covers(text)


@pytest.mark.parametrize("text", ["2 weeks", "Week 100", "Week 2 000 users", "Month 5,5"])
def test_a_figure_beside_such_words_still_counts(text):
    assert not Figures(skip_names=True).covers(text)


def test_more_can_be_added():
    figures = Figures("10", skip_names=True)
    figures.add("20 000")
    assert figures.covers("20,000 for 10") and not figures.covers("30")


def test_a_long_column_of_figures_is_not_slow():
    figures = Figures(" ".join(["123"] * 20_000))
    assert figures.covers("123") and not figures.covers("124")
