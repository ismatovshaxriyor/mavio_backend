"""Which quotes are accepted, and how the text that is sent is shared between pages."""

from types import SimpleNamespace

import pytest

from apps.agent.pipelines.analyze_product import MAX_TEXT, _Checker, _excerpts, _pages


def source(text, type="note"):
    return SimpleNamespace(pk="s", text=text, type=type)


def check(text, quote, value="Release tool"):
    return _Checker([source(text)]).check(value, 1, quote)


@pytest.mark.parametrize(
    "in_source,in_quote",
    [
        ("It\u2019s the founder\u2019s tool", "It's the founder's tool"),
        ("It's the founder's tool", "It\u2019s the founder\u2019s tool"),
        ("We call it \u201cship notes\u201d here", 'We call it "ship notes" here'),
        ('We call it "ship notes" here', "We call it \u00abship notes\u00bb here"),
        ("Fast \u2014 and built for real\u2011time teams", "Fast - and built for real-time teams"),
        ("Plans for 5-10 people only", "Plans for 5\u201310 people only"),
        ("Auto\u00admatic change\u200blogs for you", "Automatic changelogs for you"),
        ("Automatic changelogs for you", "Auto\u00admatic change\u200blogs\ufeff for you"),
    ],
)
def test_typography_does_not_lose_a_quote(in_source, in_quote):
    found = check(f"Before. {in_source}. After.", in_quote)
    assert found is not None
    assert found["quote"] == in_quote  # stored as the model gave it


@pytest.mark.parametrize(
    "quote",
    [
        "It's the founder's tool for $39",  # another number
        "It's the funder's tool for $29",  # another word
        "It's the founders tool for $29",  # a letter's mark left out
        "Its the founder's tool for $29",
        "\u200b" * 20 + "tool",  # nothing to see
    ],
)
def test_words_and_numbers_still_have_to_match(quote):
    assert check("It\u2019s the founder\u2019s tool for $29.", quote) is None


def test_a_figure_still_has_to_be_in_the_source():
    text = "Plans from 5\u201310 seats, all of them."
    assert check(text, "Plans from 5-10 seats", value="5-10 seats")
    assert check(text, "Plans from 5-10 seats", value="5-20 seats") is None


def lengths(sources):
    """Characters of text sent for each page of each source."""
    return [
        [len(block.partition("\n")[2] if s.type != "note" else block) for block in blocks]
        for s, blocks in zip(sources, (e.split("\n\n") for e in _excerpts(sources)), strict=True)
    ]


def site(*sizes, url="https://acme.test/page"):
    return source("\n\n".join(f"{url}{n}\n{'w' * size}" for n, size in enumerate(sizes)), "website")


def total(sources):
    return sum(len(excerpt) for excerpt in _excerpts(sources))


def test_room_that_short_pages_leave_goes_to_long_ones():
    sources = [site(100_000), *(source("n" * 100) for _ in range(20))]
    website, *notes = lengths(sources)
    assert notes == [[100]] * 20
    assert website[0] > MAX_TEXT - 2500
    assert total(sources) <= MAX_TEXT


def test_the_website_keeps_half_among_many_long_sources():
    sources = [site(30_000, 30_000), *(source("n" * 30_000) for _ in range(40))]
    website, *notes = lengths(sources)
    assert sum(website) >= MAX_TEXT // 2 - 100
    assert all(note[0] > 0 for note in notes)
    assert total(sources) <= MAX_TEXT


def test_everything_short_is_sent_whole():
    sources = [site(300, 400), source("n" * 500)]
    assert lengths(sources) == [[300, 400], [500]]


def test_no_page_is_left_out_of_the_largest_possible_product():
    long_url = "https://acme.test/" + "p" * 1900
    sources = [site(*[50_000] * 5, url=long_url) for _ in range(50)]
    assert sum(len(_pages(s)) for s in sources) == 250
    assert all(block.count("w") > 0 for e in _excerpts(sources) for block in e.split("\n\n"))
    assert total(sources) <= MAX_TEXT
