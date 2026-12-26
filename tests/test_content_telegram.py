"""The stored form of a post: what is shown is what is sent."""

import time

import pytest

from apps.content import telegram

EMOJI = "😀"


@pytest.mark.parametrize(
    ("text", "units"),
    [("abc", 3), ("Привет", 6), ("oʻzbek gʻoya", 12), (EMOJI, 2), ("👨‍👩‍👧", 8), ("é", 1)],
)
def test_length_is_counted_in_utf16_units(text, units):
    assert telegram.read(text).length == units


def test_tags_and_entities_do_not_count():
    post = telegram.read('<b>Hi</b> <a href="https://a.io/x">&lt;you&gt; &amp; me</a>')
    assert post.text == "Hi <you> & me"
    assert post.length == len(post.text)


def test_canonical_form_is_stable_and_safe():
    raw = '  <strong>A</strong> <em>b</em> <del>c</del> 1 &lt; 2 & "3"\r\n<b>&#60;script&#62;</b> '
    stored = telegram.canonical(raw)
    assert stored == ('<b>A</b> <i>b</i> <s>c</s> 1 &lt; 2 &amp; "3"\n<b>&lt;script&gt;</b>')
    assert telegram.canonical(stored) == stored


@pytest.mark.parametrize(
    "body",
    [
        "<script>x</script>",
        '<img src="x">',
        '<b onclick="x">a</b>',
        '<a href="javascript:alert(1)">a</a>',
        '<a href="tg://user?id=1">a</a>',
        '<a href="https://a.io" title="x">a</a>',
        '<a href="https://a.io"><a href="https://b.io">x</a></a>',
        "<blockquote><blockquote>x</blockquote></blockquote>",
        "<code><b>x</b></code>",
        "<b><code>x</code></b>",
        "<b><i>x</b></i>",
        "<b>open",
        "a <b",
        "<!-- x -->",
        "<br/>",
        "x" * (telegram.MAX_STORED + 1),
    ],
)
def test_what_telegram_or_we_do_not_allow_is_refused(body):
    with pytest.raises(telegram.FormattingError):
        telegram.read(body)


def test_reordering_and_control_characters_are_removed():
    assert telegram.canonical("a‮b\x00c") == "abc"


def test_every_clickable_address_is_listed():
    post = telegram.read('<a href="https://a.io/1">here</a> and https://b.io/2.')
    assert post.links == ("https://a.io/1", "https://b.io/2")
    assert post.anchors == (("here", "https://a.io/1"),)


def test_written_text_never_becomes_formatting():
    body = telegram.write("<b>x", ["</b> <a href='https://evil.io'>y</a>"], link="https://a.io")
    post = telegram.read(body)
    assert post.anchors == () and body.startswith("<b>&lt;b&gt;x</b>")


@pytest.mark.parametrize("body", ["R&D", "AT&T and R&D &", "<b>x</b> &", "5 < 6 &"])
def test_a_lone_ampersand_is_text(body):
    post = telegram.read(body.replace("5 < 6", "5 &lt; 6"))
    assert post.text.endswith(body[-1])


def test_a_hostile_long_body_is_read_quickly():
    started = time.monotonic()
    for body in ("http://" * 2800, "<b></b>" * 2800, "&" * 19_000, "a." * 9000):
        telegram.read(body)
    assert time.monotonic() - started < 2
